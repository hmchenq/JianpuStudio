# -*- coding: utf-8 -*-
"""外接视觉模型识谱：任何 OpenAI 兼容的 /chat/completions 视觉接口。

在设置中填写 Base URL（如 https://api.openai.com/v1 、
https://dashscope.aliyuncs.com/compatible-mode/v1 、https://api.siliconflow.cn/v1 等）、
API Key 与模型名（需支持图片输入，如 gpt-4o / qwen-vl-max / gemini-2.0-flash 等）。
"""
from __future__ import annotations

import base64
import io
import json
import re
import urllib.error
import urllib.request
from typing import Callable

from .ocr_common import RecognizeResult, looks_like_notation_text
from .ocr_local import RecognizeError

_MAX_SIDE = 1800
_MAX_BYTES = 3_500_000

SYSTEM_PROMPT = """你是一位专业的简谱（数字谱）制谱师。你的任务是读取图片中的简谱，并把它转写成规定的纯文本格式。
必须只输出一个 JSON 对象，不要输出任何解释、Markdown 代码块或多余文字。"""

USER_PROMPT = """请识别这张图片里的简谱，并严格按下面的 JSON 结构输出：
{
  "title": "标题（没有则留空）",
  "author": "作者/作词作曲/民歌来源（没有则留空）",
  "key": "调号，格式 1=C、1=bE、1=#F 等（没有则填 1=C）",
  "time": "拍号，如 4/4 或 3/4（没有则填 4/4）",
  "bpm": 速度数字（没有则填 null），
  "jianpu": "简谱正文"
}

“jianpu”正文语法（务必严格遵守，每行是一行谱，行内用空格分隔记号）：
1. 音符用数字 1 2 3 4 5 6 7 表示，休止符为 0。
2. 高八度在数字后加半角单引号 '（两个就是高两个八度），低八度加逗号 ,（两个就是低两个八度），如 1'、5,。
3. 每个数字默认是一拍（四分音符）。减时线：一条减时线在数字后加一个下划线，如 5_ 是八分音符；两条减时线加两个下划线 6__ 是十六分音符；三条就加三个下划线。
4. 附点写在减时线标记之前，如 6. 是附点四分、5._ 是附点八分、6.__ 是附点十六分。
5. 延长线（增时线）每条占一拍，写作 - ，如 1' - - - 表示这个音延长到四拍。
6. 升降号写在数字前，如 #1、b7（不写还原号）。
7. 连音线（延音线）连接的相同音不拆分、不重复写，只保留一个音并把时值相加：例如“1'~ 1'”合为 2 拍写成 1' - ，“5_~ 5_”合为八分拍写成 5。圆滑线（不同音之间）忽略即可。
8. 同时发声的和弦（上下叠写的音）写作 [1 3 5] ，整个和弦的时值写在方括号后，如 [1 3 5]_ 表示八分音符和弦、[1 3 5] 表示一拍、[1 3 5]._ 表示附点八分。
9. 小节之间用 | 分隔（每行首尾各写一个 |，行尾可省略）。尽量保持图片中的小节划分。
10. 如果谱面是多个声部/多段歌词对应同一旋律，只写一条旋律。如果图片中有上下两个并行的谱表且明显是合奏或伴奏声部（例如旋律 + 伴奏和弦），请用新的一行 “[音轨] 名称” 来区分各声部，紧跟着写该声部的各小节行；例如：
[音轨] 旋律
| 3 3 5_ 6_ 1' | ...
[音轨] 伴奏
| 1 - - - | ...   （若伴奏是柱式和弦则写 [1 3 5] - - - ）
11. 不要写歌词，不要写“第几行”“小节号”，不要输出无法识别的说明。数字 8、9 不允许出现。
12. 逐小节仔细核对时值总和是否与拍号相符（例如 4/4 每小节 4 拍），并仔细检查减时线下方的数字个数、附点与八度点。

只输出 JSON。"""


def normalize_base_url(base_url: str) -> str:
    """把用户填写的 Base URL 规范化成 chat/completions 完整地址。"""
    u = (base_url or "").strip().rstrip("/")
    if not u:
        return ""
    if u.endswith("/chat/completions"):
        return u
    return u + "/chat/completions"


def _prepare_image(image_path: str) -> tuple[str, str]:
    """读取图片，必要时缩小并转 JPEG，返回 (data_url, mime)。"""
    with open(image_path, "rb") as f:
        raw = f.read()
    ext = image_path.lower().rsplit(".", 1)[-1] if "." in image_path else ""
    mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
            "webp": "image/webp", "bmp": "image/bmp"}.get(ext, "")
    data = raw
    need_convert = (not mime) or len(raw) > _MAX_BYTES
    if not need_convert:
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as im:
                if max(im.size) > _MAX_SIDE:
                    need_convert = True
        except Exception:
            need_convert = False
    if need_convert:
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as im:
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    bg = Image.new("RGB", im.size, (255, 255, 255))
                    bg.paste(im, mask=im.split()[-1])
                    im = bg
                elif im.mode != "RGB":
                    im = im.convert("RGB")
                if max(im.size) > _MAX_SIDE:
                    k = _MAX_SIDE / float(max(im.size))
                    im = im.resize((max(1, int(im.size[0] * k)), max(1, int(im.size[1] * k))), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=92)
                data = buf.getvalue()
                mime = "image/jpeg"
        except Exception:
            if not mime:
                mime = "image/png"
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}", mime


def _http_error_message(code: int, body: str, base_url: str) -> str:
    detail = ""
    try:
        j = json.loads(body)
        err = j.get("error")
        if isinstance(err, dict):
            detail = str(err.get("message") or err.get("code") or "")
        elif err:
            detail = str(err)
        elif j.get("message"):
            detail = str(j.get("message"))
    except Exception:
        detail = (body or "").strip()[:200]
    hint = ""
    if code == 401:
        hint = "（API Key 无效或未填写，请在“设置 → 图片识别”中检查）"
    elif code == 404:
        hint = "（接口地址或模型名可能不对：Base URL 一般以 /v1 结尾，模型需支持图片输入）"
    elif code == 429:
        hint = "（请求过于频繁或额度不足，请稍后再试）"
    elif code in (400, 422):
        hint = "（请求被拒绝：可能是模型不支持图片输入，或图片过大）"
    msg = f"外接模型返回错误 HTTP {code}{hint}"
    if detail:
        msg += f"：{detail[:300]}"
    return msg


def _post(url: str, api_key: str, payload: dict, timeout: float) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}",
               "User-Agent": "JianpuStudio/1.0"}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        raise RecognizeError(_http_error_message(e.code, body, url)) from e
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        raise RecognizeError(f"无法连接到外接模型服务：{reason}。请检查网络、代理与 Base URL。") from e
    except TimeoutError as e:
        raise RecognizeError("外接模型响应超时，请稍后重试或换用更快的模型。") from e
    try:
        return json.loads(text)
    except Exception as e:
        raise RecognizeError(f"外接模型返回的内容不是合法 JSON：{text[:200]}") from e


def _content_text(resp: dict) -> str:
    choices = resp.get("choices") or []
    if not choices:
        err = resp.get("error")
        if err:
            raise RecognizeError(f"外接模型返回错误：{str(err)[:300]}")
        raise RecognizeError("外接模型没有返回内容（choices 为空）。")
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                parts.append(str(p.get("text") or ""))
            elif isinstance(p, str):
                parts.append(p)
        content = "".join(parts)
    return str(content or "")


def _extract_json(text: str) -> dict | None:
    s = (text or "").strip()
    if not s:
        return None
    # 去掉 ```json ... ``` 围栏
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    try:
        v = json.loads(s)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    # 找最外层花括号
    start = s.find("{")
    end = s.rfind("}")
    if start >= 0 and end > start:
        frag = s[start:end + 1]
        try:
            v = json.loads(frag)
            if isinstance(v, dict):
                return v
        except Exception:
            # 常见小毛病：尾逗号、单引号；再尝试修剪
            frag2 = re.sub(r",\s*([}\]])", r"\1", frag)
            try:
                v = json.loads(frag2)
                if isinstance(v, dict):
                    return v
            except Exception:
                pass
    return None


_TRACK_RE = re.compile(r"^\[\s*音轨\s*\]\s*(.*)$")


def _clean_body_lines(raw_lines: list[str]) -> list[str]:
    out: list[str] = []
    for ln in raw_lines:
        s = (ln or "").strip()
        if not s:
            continue
        if s.startswith("```") or set(s) <= set("-—=_*"):
            continue
        s = s.replace("｜", "|").replace("’", "'").replace("‘", "'").replace("，", ",")
        s = s.replace("。", ".").replace("〜", "~").replace("～", "~").replace("－", "-")
        s = re.sub(r"\s+", " ", s).strip()
        m = _TRACK_RE.match(s)
        if m:
            name = (m.group(1) or "").strip(" []【】")
            if name:
                out.append(f"[音轨] {name}")
            continue
        if looks_like_notation_text(s):
            # 去掉中文以外的噪声后仍保留 | 与记号
            if any(ch.isdigit() for ch in s):
                out.append(s)
    return out


def _to_float(v) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(str(v).strip().lower().replace("bpm", "").strip())
    except Exception:
        m = re.search(r"\d+(?:\.\d+)?", str(v))
        if not m:
            return None
        f = float(m.group(0))
    return f if 20 <= f <= 400 else None


def _normalize_key(v) -> str:
    s = str(v or "").strip().replace("♯", "#").replace("♭", "b").replace("＝", "=").replace(" ", "")
    if not s:
        return "1=C"
    m = re.search(r"1[=＝]?\s*([#b]?)\s*([A-Ga-g])\s*([#b]?)", s)
    if m:
        acc = ""
        if m.group(1):
            acc = m.group(1)
        elif m.group(3):
            acc = m.group(3)
        return "1=" + acc + m.group(2).upper()
    return "1=C"


def _normalize_time(v) -> str:
    s = str(v or "").strip().replace("／", "/").replace(" ", "")
    m = re.search(r"(\d{1,2})/(\d{1,2})", s)
    if m:
        return f"{int(m.group(1))}/{int(m.group(2))}"
    return "4/4"


def recognize_api(image_path: str, base_url: str, api_key: str, model: str,
                  timeout: float = 120.0, progress: Callable[[str], None] | None = None,
                  temperature: float = 0.0) -> RecognizeResult:
    """调用外接的 OpenAI 兼容视觉模型识别简谱图片。"""
    say = progress or (lambda _m: None)
    base_url = (base_url or "").strip()
    api_key = (api_key or "").strip()
    model = (model or "").strip()
    if not base_url:
        raise RecognizeError("尚未填写外接模型的接口地址（Base URL）。请在“设置 → 图片识别”中填写。")
    if not model:
        raise RecognizeError("尚未填写外接模型的模型名称。请在“设置 → 图片识别”中填写。")
    url = normalize_base_url(base_url)
    say("正在准备图片并请求外接视觉模型…")
    data_url, _mime = _prepare_image(image_path)
    payload = {
        "model": model,
        "temperature": temperature,
        "max_tokens": 3000,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": USER_PROMPT},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]},
        ],
    }
    headers_ok = bool(api_key)
    if not headers_ok:
        # 少数本地推理服务（如本地 vLLM/Ollama）不需要 Key；仍允许空 Key 尝试
        api_key = "EMPTY"
    resp = _post(url, api_key, payload, timeout)
    if progress:
        progress("正在解析模型返回的简谱…")
    text = _content_text(resp).strip()
    obj = _extract_json(text)

    res = RecognizeResult(engine="api")
    res.raw_text = text
    if obj is not None:
        res.title = str(obj.get("title") or "").strip()
        res.author = str(obj.get("author") or "").strip()
        res.key_text = _normalize_key(obj.get("key"))
        res.time_text = _normalize_time(obj.get("time"))
        res.bpm = _to_float(obj.get("bpm"))
        body = obj.get("jianpu")
        if isinstance(body, list):
            raw_lines = [str(x) for x in body]
        else:
            raw_lines = str(body or "").splitlines()
        res.body_lines = _clean_body_lines(raw_lines)
    else:
        # 模型没按 JSON 输出：尝试从文本里抽正文行
        lines = _clean_body_lines(text.splitlines())
        res.body_lines = lines
        mk = re.search(r"1\s*=\s*[#b]?\s*[A-Ga-g]", text)
        if mk:
            res.key_text = _normalize_key(mk.group(0))
        mt = re.search(r"\b(\d{1,2}/\d{1,2})\b", text)
        if mt:
            res.time_text = _normalize_time(mt.group(1))

    res.log = [f"外接模型：{model} @ {base_url}"]
    if obj is None:
        res.log.append("提示：模型未按 JSON 格式返回，已尽力从文本中提取简谱行，请仔细核对。")
    if res.title:
        res.log.append(f"标题：{res.title}" + (f"　作者：{res.author}" if res.author else ""))
    res.log.append(f"调号 {res.key_text} · 拍号 {res.time_text}"
                   + (f" · 速度 {res.bpm:g}" if res.bpm else ""))
    res.log.append("提示：AI 识别结果可能有误，请在“简谱文本”中核对减时线、八度点、附点与小节线。")
    if not res.body_lines:
        raise RecognizeError("外接模型返回了内容，但没有解析出可用的简谱行。原文：\n" + text[:400])
    return res


def check_connection(base_url: str, api_key: str, timeout: float = 15.0) -> tuple[bool, str]:
    """测试接口是否可用：GET {base}/models（部分服务不支持时返回提示）。"""
    u = (base_url or "").strip().rstrip("/")
    if not u:
        return False, "请先填写 Base URL"
    if u.endswith("/chat/completions"):
        root = u[: -len("/chat/completions")]
    else:
        root = u
    url = root + "/models"
    headers = {"Authorization": f"Bearer {(api_key or '').strip() or 'EMPTY'}", "User-Agent": "JianpuStudio/1.0"}
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        try:
            j = json.loads(body)
            ids = [str(it.get("id")) for it in (j.get("data") or []) if isinstance(it, dict) and it.get("id")]
            if ids:
                shown = "、".join(ids[:6]) + ("…" if len(ids) > 6 else "")
                return True, f"连接成功，共 {len(ids)} 个模型：{shown}"
        except Exception:
            pass
        return True, "连接成功"
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, f"连接失败：HTTP {e.code}，API Key 可能无效或没有权限。"
        if e.code == 404:
            return False, "连接失败：HTTP 404，接口地址可能不对（通常应以 /v1 结尾）。"
        return False, f"连接失败：HTTP {e.code}"
    except Exception as e:
        return False, f"连接失败：{getattr(e, 'reason', e)}"