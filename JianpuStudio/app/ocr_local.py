# -*- coding: utf-8 -*-
"""本地图片简谱识别：PP-OCR 文字识别 + 字体模板匹配 + 连通域版面几何分析。

流程：
 1. RapidOCR 找出标题/调号/拍号/作者等文字区域并遮罩；
 2. 二值化 + 连通域分析，区分数字、减时线、延长线、小节线、附点/八度点、升降号；
 3. 每个数字用识别模型分类，失败时用系统字体渲染的 0-7 模板兜底；
 4. 按“点在数字上/下方/右方”还原八度点、附点，按符杠线还原减时线；
 5. 按小节线和小节行拼成简谱文本 DSL。
"""
from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .ocr_common import RecognizeResult


class RecognizeError(RuntimeError):
    pass


# 本地 OCR 模型路径设置项（留空 = 使用随程序内置的 PP-OCRv3 ONNX 模型）
OCR_DET_KEY = "ocr/local_det_model"
OCR_REC_KEY = "ocr/local_rec_model"
OCR_CLS_KEY = "ocr/local_cls_model"

_ENGINE = None
_TEMPLATES: list[tuple[str, np.ndarray]] | None = None
_MODEL_CFG: dict[str, str] = {"det": "", "rec": "", "cls": ""}


def _norm_model_path(path) -> str:
    return os.path.abspath(os.path.expanduser(str(path).strip())) if str(path or "").strip() else ""


def validate_local_ocr_paths(det: str = "", rec: str = "", cls: str = "") -> None:
    """校验用户提供的本地 ONNX 模型路径。留空表示沿用内置模型。"""
    labels = {"det": "文字检测模型（det）", "rec": "文字识别模型（rec）", "cls": "方向分类模型（cls）"}
    for key, raw in (("det", det), ("rec", rec), ("cls", cls)):
        p = _norm_model_path(raw)
        if not p:
            continue
        if not os.path.exists(p):
            raise ValueError(f"{labels[key]}不存在：{p}")
        if not os.path.isfile(p):
            raise ValueError(f"{labels[key]}不是文件：{p}")
        if not p.lower().endswith(".onnx"):
            raise ValueError(f"{labels[key]}需要是 RapidOCR 兼容的 .onnx 模型文件：{p}")


def local_ocr_config() -> dict[str, str]:
    """当前生效的本地 OCR 模型路径（空字符串 = 内置模型）。"""
    return dict(_MODEL_CFG)


def configure_local_ocr(det: str = "", rec: str = "", cls: str = "") -> None:
    """切换本地 RapidOCR 模型路径（模块级配置）；下次 get_engine 时按新配置重建。"""
    global _ENGINE, _MODEL_CFG
    validate_local_ocr_paths(det, rec, cls)
    new_cfg = {"det": _norm_model_path(det), "rec": _norm_model_path(rec), "cls": _norm_model_path(cls)}
    if new_cfg == _MODEL_CFG and _ENGINE is not None:
        return
    _MODEL_CFG = new_cfg
    _ENGINE = None


def _build_engine(det: str = "", rec: str = "", cls: str = ""):
    try:
        from rapidocr_onnxruntime import RapidOCR
    except Exception as exc:  # pragma: no cover
        raise RecognizeError(f"本地识别模型加载失败：{exc}") from exc
    kwargs = {}
    if det:
        kwargs["det_model_path"] = det
    if rec:
        kwargs["rec_model_path"] = rec
    if cls:
        kwargs["cls_model_path"] = cls
    try:
        return RapidOCR(**kwargs)
    except Exception as exc:
        raise RecognizeError(f"本地识别模型加载失败：{exc}") from exc


def get_engine():
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = _build_engine(_MODEL_CFG.get("det", ""), _MODEL_CFG.get("rec", ""),
                                _MODEL_CFG.get("cls", ""))
    return _ENGINE


def describe_local_ocr_config() -> str:
    """给界面显示的一行本地模型说明。"""
    cfg = _MODEL_CFG
    names = {"det": "检测", "rec": "识别", "cls": "方向"}
    used = [f"{names[k]}={os.path.basename(cfg[k])}" for k in ("det", "rec", "cls") if cfg.get(k)]
    if not used:
        return "当前：内置 PP-OCRv3 轻量模型（RapidOCR / Apache-2.0）"
    return "当前：自定义本地 OCR 模型（" + "，".join(used) + "；未指定项沿用内置）"


def test_local_ocr_engine(det: str = "", rec: str = "", cls: str = "") -> tuple[bool, str]:
    """测试一组路径能否成功构建 RapidOCR 引擎（不替换正在使用的引擎）。"""
    try:
        validate_local_ocr_paths(det, rec, cls)
        eng = _build_engine(_norm_model_path(det), _norm_model_path(rec), _norm_model_path(cls))
        # 轻量自检：确认检测/识别/分类模块已实际加载
        mods = []
        if getattr(eng, "text_detector", None) is not None:
            mods.append("检测")
        if getattr(eng, "text_recognizer", None) is not None:
            mods.append("识别")
        if getattr(eng, "text_cls", None) is not None and getattr(eng, "use_angle_cls", False):
            mods.append("方向分类")
        if not mods:
            return False, "模型加载后没有可用的检测/识别模块，请检查 ONNX 文件是否与 RapidOCR 兼容。"
        return True, "加载成功（" + "、".join(mods) + "）。保存并切到该配置后生效。"
    except Exception as exc:
        return False, str(exc)


# --------------------------------------------------------------------------- 字体模板
_FONT_FILES = [
    ("simkai.ttf", 0), ("STKAITI.TTF", 0), ("simfang.ttf", 0), ("simsun.ttc", 0),
    ("simhei.ttf", 0), ("msyh.ttc", 0), ("msyhbd.ttc", 0), ("Deng.ttf", 0), ("Dengb.ttf", 0),
    ("arial.ttf", 0), ("times.ttf", 0), ("cour.ttf", 0),
]


def _norm_glyph(g: np.ndarray) -> np.ndarray:
    v = cv2.resize(g.astype(np.float32), (32, 48), interpolation=cv2.INTER_AREA)
    v = v - float(v.mean())
    n = float(np.linalg.norm(v))
    return v / (n + 1e-6)


def _get_templates() -> list[tuple[str, np.ndarray]]:
    global _TEMPLATES
    if _TEMPLATES is not None:
        return _TEMPLATES
    tpl: list[tuple[str, np.ndarray]] = []
    font_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for fn, idx in _FONT_FILES:
        path = os.path.join(font_dir, fn)
        if not os.path.exists(path):
            continue
        try:
            font = ImageFont.truetype(path, 64, index=idx)
        except Exception:
            continue
        for d in "01234567":
            try:
                im = Image.new("L", (140, 140), 0)
                ImageDraw.Draw(im).text((24, 12), d, fill=255, font=font)
                a = np.array(im)
                ys, xs = np.where(a > 40)
                if len(xs) == 0:
                    continue
                g = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1] / 255.0
                tpl.append((d, _norm_glyph(g)))
            except Exception:
                continue
    _TEMPLATES = tpl
    return tpl


def _template_scores(glyph_bin: np.ndarray) -> dict[str, float]:
    tpl = _get_templates()
    if not tpl:
        return {}
    v = _norm_glyph(glyph_bin)
    best: dict[str, float] = {}
    for d, t in tpl:
        s = float((v * t).sum())
        if d not in best or s > best[d]:
            best[d] = s
    return best


# --------------------------------------------------------------------------- 小工具
def _median(vals, default=0.0):
    return float(np.median(vals)) if vals else default


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _split_merged_dot(bw, x: int, y: int, w: int, h: int, hh: float):
    """把“高八度点粘在数字顶部”的连通域（像字母 i）拆成点与数字两个连通域。"""
    sub = bw[y:y + h, x:x + w] > 0
    row_w = sub.sum(axis=1)
    if row_w.size != h:
        return None
    lo = max(1, int(0.05 * h))
    hi = max(lo + 1, int(0.48 * h))
    if hi > h - 1:
        return None
    neck = lo + int(np.argmin(row_w[lo:hi]))
    body_top = neck + 1
    body = sub[body_top:]
    body_h = int(body.shape[0])
    if not (0.80 * hh <= body_h <= 1.18 * hh):
        return None
    body_cols = np.where(body.any(axis=0))[0]
    body_rows = np.where(body.any(axis=1))[0]
    if body_cols.size == 0 or body_rows.size == 0:
        return None
    body_w = int(body_cols[-1] - body_cols[0] + 1)
    if not (0.22 * hh <= body_w <= 1.05 * hh):
        return None
    dot = sub[:neck + 1]
    dot_rows = np.where(dot.any(axis=1))[0]
    dot_cols = np.where(dot.any(axis=0))[0]
    if dot_rows.size == 0 or dot_cols.size == 0:
        return None
    dot_h = int(dot_rows[-1] - dot_rows[0] + 1)
    dot_w = int(dot_cols[-1] - dot_cols[0] + 1)
    if not (0.08 * hh <= max(dot_h, dot_w) <= 0.40 * hh):
        return None
    # 真正的八度点是实心圆点：高度、面积、相对宽度都要够；数字自身的顶部尖角不算
    if dot_h < 0.14 * hh or dot_w < 0.40 * body_w or int(dot.sum()) < 0.020 * hh * hh:
        return None
    # 必须确实存在“束腰”：最窄处明显窄于数字主体
    if row_w[neck] > 0.62 * body_w and row_w[neck] > 0.45 * hh:
        return None
    out = [
        (x + int(dot_cols[0]), y + int(dot_rows[0]), dot_w, dot_h, int(dot.sum())),
        (x + int(body_cols[0]), y + body_top + int(body_rows[0]), body_w,
         int(body_rows[-1] - body_rows[0] + 1), int(body.sum())),
    ]
    return out


# --------------------------------------------------------------------------- 主流程
def recognize_local(image_path: str, progress=None) -> RecognizeResult:
    def say(msg: str):
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    say("正在读取图片…")
    try:
        im = Image.open(image_path)
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception as exc:
        raise RecognizeError(f"无法打开图片：{exc}") from exc

    # 调整尺寸：过小放大、过大缩小，兼顾速度与精度
    w0, h0 = im.size
    mx = max(w0, h0)
    if mx > 3600:
        s = 3600.0 / mx
        im = im.resize((int(w0 * s), int(h0 * s)), Image.LANCZOS)
    elif mx < 1100:
        s = min(2.0, 1500.0 / max(1, mx))
        if s > 1.05:
            im = im.resize((int(w0 * s), int(h0 * s)), Image.LANCZOS)

    arr_rgb = np.array(im)
    H, W = arr_rgb.shape[:2]
    arr_bgr = np.ascontiguousarray(arr_rgb[:, :, ::-1])
    gray = cv2.cvtColor(arr_bgr, cv2.COLOR_BGR2GRAY)

    engine = get_engine()

    # ---- 1. 整图文字 OCR：识别标题/调号/拍号/作者，并遮罩掉非谱面文字
    say("正在识别标题与调号信息…")
    ocr_items: list[dict] = []
    try:
        res, _ = engine(arr_bgr)
    except Exception as exc:
        res = []
        say(f"文字检测异常（{exc}），继续使用几何识别…")
    for item in (res or []):
        try:
            box, text, score = item[0], item[1], float(item[2])
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            ocr_items.append({"bbox": (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))),
                              "text": (text or "").strip(), "score": score})
        except Exception:
            continue

    mask = np.zeros((H, W), np.uint8)

    def is_notation_like(it: dict) -> bool:
        """True 表示这块 OCR 结果不是需要遮罩的说明文字（保留给几何分析处理）。"""
        t = it["text"]
        if not t:
            return True
        # 整行只有横线/竖线符号：多半是 OCR 把减时线、延长线或小节线读成了文字
        if all(ch in "—–−－-_.·~丨|｜ " for ch in t):
            return True
        if any("\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af" for ch in t):
            # 单独一个“一”可能是横线误读，不遮罩
            if len(t.strip()) == 1 and t.strip() == "一":
                x0, y0, x1, y1 = it["bbox"]
                if (x1 - x0) > 2.0 * max(1, y1 - y0):
                    return True
            return False
        if any(ch in "=＝/／♩♪" for ch in t):
            return False
        # 不含中文和乐理符号的碎片（可能是 OCR 对谱面数字/符号的零散识别）一律不遮罩
        return True

    for it in ocr_items:
        if not is_notation_like(it):
            x0, y0, x1, y1 = it["bbox"]
            cv2.rectangle(mask, (max(0, x0 - 3), max(0, y0 - 3)), (min(W - 1, x1 + 3), min(H - 1, y1 + 3)),
                          255, -1)

    # ---- 2. 二值化
    thr, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ink = float(bw.mean()) / 255.0
    if ink > 0.42:                                      # 深色底浅色字
        bw = 255 - bw
        ink = 1.0 - ink
    if ink < 0.0022 or ink > 0.35:
        bw2 = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 15)
        ink2 = float(bw2.mean()) / 255.0
        if 0.0022 <= ink2 <= 0.30:
            bw = bw2
            if ink > 0.42:
                bw = 255 - bw
    bw[mask > 0] = 0

    # ---- 3. 连通域与数字高度估计
    say("正在分析谱面版面…")
    n, labels, stats, cents = cv2.connectedComponentsWithStats(bw, 8)
    comps = []
    for i in range(1, n):
        x, y, w, h, area = (int(stats[i][0]), int(stats[i][1]), int(stats[i][2]),
                             int(stats[i][3]), int(stats[i][4]))
        if area >= 4:
            comps.append((x, y, w, h, area))
    if not comps:
        raise RecognizeError("图片里没有检测到清晰的前景笔画，请换一张更清晰、光线更均匀的图片。")

    heights = [h for (x, y, w, h, area) in comps
               if area >= 10 and 6 <= h <= 0.3 * H and 0.12 <= w / float(h) <= 1.15]
    if not heights:
        raise RecognizeError("没有找到像简谱数字的笔画，请确认图片内容是简谱（数字 1-7 与 0）。")
    hist = Counter(heights)
    best_h, best_score = None, -1
    for h in range(min(hist), max(hist) + 1):
        sc = hist.get(h - 1, 0) + hist.get(h, 0) * 2 + hist.get(h + 1, 0)
        if sc > best_score:
            best_h, best_score = h, sc
    peak = float(best_h)
    near = [h for h in heights if abs(h - peak) <= max(2.0, 0.12 * peak)]
    hh = _median(near, peak)
    say(f"数字字高约 {hh:.1f} 像素")

    # 高八度点与窄数字“1”粘连时（形如 i），按行宽束腰切分成“点 + 数字”
    split_comps = []
    for (x, y, w, h, area) in comps:
        if 1.02 * hh <= h <= 1.75 * hh and 0.22 * hh <= w <= 1.10 * hh:
            parts = _split_merged_dot(bw, x, y, w, h, hh)
            if parts:
                split_comps.extend(parts)
                continue
        split_comps.append((x, y, w, h, area))
    comps = split_comps

    # ---- 4. 分类连通域
    digits_raw, flats, dots, bars = [], [], [], []
    for (x, y, w, h, area) in comps:
        if h >= 1.16 * hh and w <= 0.32 * hh and h / float(max(1, w)) >= 2.8:
            bars.append({"x": x, "y": y, "w": w, "h": h, "cy": y + h / 2.0})
        elif h <= 0.30 * hh and w >= 0.42 * hh and w / float(max(1, h)) >= 2.0:
            flats.append({"x": x, "y": y, "w": w, "h": h, "cy": y + h / 2.0, "cx": x + w / 2.0})
        elif (0.06 * hh <= max(w, h) <= 0.36 * hh and 4 <= area <= 0.11 * hh * hh
              and 0.40 <= w / float(max(1, h)) <= 2.4):
            dots.append({"x": x, "y": y, "w": w, "h": h, "cx": x + w / 2.0, "cy": y + h / 2.0})
        elif 0.50 * hh <= h <= 1.17 * hh and 0.12 * hh <= w <= 1.08 * hh and w / float(h) <= 1.12 \
                and area >= 0.035 * hh * hh:
            digits_raw.append({"x": x, "y": y, "w": w, "h": h, "cx": x + w / 2.0,
                               "cy": y + h / 2.0, "top": float(y), "bot": float(y + h)})
    if not digits_raw:
        raise RecognizeError("未识别到简谱数字（1-7 / 0）。本地模型适合清晰的印刷谱，照片可尝试外接视觉模型。")

    # ---- 5. 数字分类：识别模型为主，字体模板兜底
    say(f"正在识别 {len(digits_raw)} 个符号…")
    crops = []
    for d in digits_raw:
        x, y, w, h = d["x"], d["y"], d["w"], d["h"]
        pad = max(2, int(round(0.14 * h)))
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
        crop = arr_bgr[y0:y1, x0:x1]
        ch, cw = crop.shape[:2]
        target_w = max(cw, int(ch * 0.62))
        if target_w > cw:
            bg = tuple(int(v) for v in np.median(crop.reshape(-1, 3), axis=0))
            canvas = np.empty((ch, target_w, 3), np.uint8)
            canvas[:] = bg
            ox = (target_w - cw) // 2
            canvas[:, ox:ox + cw] = crop
            crop = canvas
        crop = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        crops.append(crop)
    rec_res = [("", 0.0)] * len(crops)
    if crops:
        try:
            out, _ = engine.text_recognizer(crops)
            if out and len(out) == len(crops):
                rec_res = [(str(t or "").strip(), float(s or 0.0)) for t, s in out]
        except Exception as exc:
            say(f"识别模型调用异常（{exc}），改用模板匹配。")

    digits: list[dict] = []
    accidentals: list[dict] = []
    n_rec = n_tpl = 0
    for d, (txt, sc) in zip(digits_raw, rec_res):
        x, y, w, h = d["x"], d["y"], d["w"], d["h"]
        glyph = (bw[y:y + h, x:x + w] / 255.0).astype(np.float32)
        sims = _template_scores(glyph)
        tmpl_d, tmpl_s = (max(sims.items(), key=lambda kv: kv[1]) if sims else ("", 0.0))
        # 偏矮的连通域视为升降号候选
        if h < 0.74 * hh:
            if txt in ("#", "♯", "＃"):
                accidentals.append({"x": x, "y": y, "w": w, "h": h, "acc": "#", "cy": y + h / 2.0})
            elif txt in ("b", "B", "♭"):
                accidentals.append({"x": x, "y": y, "w": w, "h": h, "acc": "b", "cy": y + h / 2.0})
            continue
        digit = None
        src = None
        if len(txt) == 1 and txt in "01234567":
            digit, src = txt, "rec"
        elif txt and txt[0] in "01234567" and all(c in "01234567.," for c in txt):
            digit, src = txt[0], "rec"
        elif tmpl_s >= 0.30:
            digit, src = tmpl_d, "tmpl"
        elif len(txt) == 1 and txt.isdigit() and txt in "89":
            # 8/9 不会出现在简谱里，多半是识别模型看错了；映射到最接近的模板数字
            if tmpl_s >= 0.18:
                digit, src = tmpl_d, "tmpl"
        if digit is None:
            continue
        if src == "rec":
            n_rec += 1
        else:
            n_tpl += 1
        d["digit"] = digit
        d["src"] = src
        d["up"] = 0
        d["down"] = 0
        d["aug"] = False
        d["ul_ys"] = []          # [(中心y, 粗)]
        d["acc"] = ""
        digits.append(d)

    if len(digits) < 1:
        raise RecognizeError("未能识别出任何音符，请换一张更清晰的图片，或改用外接视觉模型。")

    # ---- 6. 聚合成行
    digits.sort(key=lambda d: (d["cy"], d["cx"]))
    rows: list[dict] = []
    for d in digits:
        placed = False
        for row in rows:
            if abs(d["cy"] - row["cy"]) <= 0.55 * hh:
                row["digits"].append(d)
                row["cy"] = float(np.mean([g["cy"] for g in row["digits"]]))
                placed = True
                break
        if not placed:
            rows.append({"digits": [d], "cy": d["cy"]})
    if not rows:
        raise RecognizeError("未能把数字组织成简谱行。")
    for row in rows:
        row["digits"].sort(key=lambda d: d["cx"])
        row["top"] = _median([d["top"] for d in row["digits"]])
        row["bot"] = _median([d["bot"] for d in row["digits"]])
        row["bars"] = []
        row["dashes"] = []

    def row_for_y(cy: float, lo: float, hi: float):
        best, best_dist = None, 1e18
        for row in rows:
            if row["top"] + lo * hh <= cy <= row["bot"] + hi * hh:
                dist = abs(cy - (row["top"] + row["bot"]) / 2.0)
                if dist < best_dist:
                    best, best_dist = row, dist
        return best

    # 小节线
    for b in bars:
        row = row_for_y(b["cy"], -0.35, 0.35)
        if row is not None:
            row["bars"].append(b)
    # 减时线 / 延长线
    flat_debug = []
    for f in flats:
        info = {"x": f["x"], "y": f["y"], "w": f["w"], "h": f["h"], "role": "none"}
        flat_debug.append(info)
        targets = []
        for row in rows:
            if not (row["bot"] - 0.10 * hh <= f["cy"] <= row["bot"] + 0.72 * hh):
                continue
            for d in row["digits"]:
                ov = _overlap(f["x"], f["x"] + f["w"], d["x"], d["x"] + d["w"])
                if ov >= 0.45 * d["w"] and f["h"] <= 0.34 * hh:
                    targets.append(d)
        if targets:
            for d in targets:
                d["ul_ys"].append((f["cy"], f["h"]))
            info["role"] = "ul"
            continue
        # 不是减时线：可能是中部的延长线“—”
        row = row_for_y(f["cy"], 0.10, -0.02)
        if row is None:
            continue
        if f["w"] < 0.70 * hh:
            info["role"] = "short"
            continue
        if any(_overlap(f["x"], f["x"] + f["w"], d["x"] - 0.05 * hh, d["x"] + d["w"] + 0.05 * hh) > 0.2 * f["w"]
               for d in row["digits"]):
            info["role"] = "overlap"
            continue
        row["dashes"].append(f)
        info["role"] = "dash"

    # 升降号挂到右侧最近的数字
    for a in accidentals:
        best, best_gap = None, 1e18
        for row in rows:
            if not (row["top"] - 0.25 * hh <= a["cy"] <= row["bot"] + 0.15 * hh):
                continue
            for d in row["digits"]:
                gap = d["x"] - (a["x"] + a["w"])
                if -0.15 * hh <= gap <= 0.60 * hh:
                    v_ok = (a["y"] + a["h"]) >= d["top"] + 0.15 * hh and a["y"] <= d["top"] + 0.75 * hh
                    if v_ok and gap < best_gap:
                        best, best_gap = d, gap
        if best is not None:
            best["acc"] = a["acc"]

    # 附点 / 八度点
    for dot in dots:
        row = row_for_y(dot["cy"], -0.98, 1.02)
        if row is None:
            continue
        ds = row["digits"]
        d = min(ds, key=lambda g: abs(g["cx"] - dot["cx"]))
        if dot["cx"] < d["cx"] - 0.45 * hh or dot["cx"] > d["cx"] + 0.85 * hh:
            continue
        n_ul = len(d["ul_ys"])
        ul_bottom = max([d["bot"]] + [uy + th / 2.0 for uy, th in d["ul_ys"]])
        if dot["cy"] < d["top"] - 0.03 * hh and dot["cy"] >= d["top"] - 0.95 * hh:
            if abs(dot["cx"] - (d["x"] + d["w"] / 2.0)) <= 0.40 * hh:
                d["up"] = min(4, d["up"] + 1)
        elif dot["cy"] > ul_bottom + 0.03 * hh and dot["cy"] <= d["bot"] + 1.0 * hh:
            if abs(dot["cx"] - (d["x"] + d["w"] / 2.0)) <= 0.40 * hh:
                d["down"] = min(4, d["down"] + 1)
        elif (d["top"] + 0.20 * hh <= dot["cy"] <= d["bot"] + 0.10 * hh
              and dot["cx"] >= d["cx"] + 0.16 * hh):
            # 右侧附点；不能越过下一个数字的左边界
            idx = ds.index(d)
            nxt_ok = (idx + 1 >= len(ds)) or (dot["cx"] <= ds[idx + 1]["x"] + 0.10 * hh)
            if nxt_ok:
                d["aug"] = True

    # ---- 7. 拼成每行文本
    rows_sorted = sorted(rows, key=lambda r: r["cy"])
    # 检测“和弦叠写”的多行（上下紧挨且横向位置大量重合）——本地模型只还原单声部旋律，这类行整组跳过
    skip_rows: set[int] = set()
    for i, row in enumerate(rows_sorted):
        for j, other in enumerate(rows_sorted):
            if i == j or j in skip_rows and i in skip_rows:
                continue
            if other["top"] > row["top"] + 0.45 * hh and other["top"] < row["bot"] + 0.85 * hh:
                hit = 0
                for d in row["digits"]:
                    if any(_overlap(d["x"], d["x"] + d["w"], e["x"] - 0.2 * hh, e["x"] + e["w"] + 0.2 * hh)
                           > 0.3 * d["w"] for e in other["digits"]):
                        hit += 1
                if hit >= max(2, int(0.5 * len(row["digits"]))):
                    skip_rows.add(i)
                    skip_rows.add(j)

    body_lines: list[str] = []
    for ri, row in enumerate(rows_sorted):
        if ri in skip_rows:
            continue
        # 谱头里的调号/速度碎片（没有小节线、没有延长线，且只有一两个“数字”）不是简谱行
        if not row.get("bars") and not row.get("dashes") and len(row.get("digits") or []) <= 2:
            continue
        items: list[tuple[float, str]] = []
        for d in row["digits"]:
            n_ul = min(4, len(d["ul_ys"]))
            tok = (d.get("acc") or "") + d["digit"]
            if d["up"]:
                tok += "'" * d["up"]
            if d["down"]:
                tok += "," * d["down"]
            if d["aug"]:
                tok += "."
            if n_ul:
                tok += "_" * n_ul
            items.append((d["cx"], tok))
        for f in row["dashes"]:
            items.append((f["x"] + f["w"] / 2.0, "-"))
        for b in row["bars"]:
            items.append((b["x"] + b["w"] / 2.0, "|"))
        items.sort(key=lambda it: it[0])
        toks = [t for _x, t in items]
        if not toks:
            continue
        # 同一位置重复的小节线去重
        dedup: list[str] = []
        for t in toks:
            if t == "|" and dedup and dedup[-1] == "|":
                continue
            dedup.append(t)
        toks = dedup
        if toks[0] != "|":
            toks.insert(0, "|")
        if toks[-1] != "|":
            toks.append("|")
        n_digits = sum(1 for t in toks if t and (t[0].isdigit() or (t[0] in "#b" and len(t) > 1)))
        if n_digits == 0:
            continue
        # 过滤可能的标题残片：只有一个数字且没有任何小节线/延长线
        if n_digits == 1 and len(toks) <= 3:
            continue
        body_lines.append(" ".join(toks))

    if not body_lines:
        raise RecognizeError("未能拼出有效的简谱行，请换一张更清晰的图片或尝试外接视觉模型。")

    # ---- 8. 解析标题 / 作者 / 调号 / 拍号 / 速度
    say("正在整理识别结果…")
    # 谱面第一行的顶边：只统计带小节线/延长线或音符较多的行，避免把谱头里的速度数字（如 “82”）当成第一行
    notation_rows = [r for r in rows if r.get("bars") or r.get("dashes") or len(r.get("digits") or []) >= 3]
    first_row_top = min((r["top"] for r in notation_rows), default=min(r["top"] for r in rows))
    meta = _parse_meta(ocr_items, first_row_top, hh)

    res_obj = RecognizeResult(
        title=meta["title"], author=meta["author"],
        key_text=meta["key"] or "1=C", time_text=meta["time"] or "4/4", bpm=meta["bpm"],
        body_lines=body_lines, engine="local",
    )
    res_obj.log = [
        f"本地识别：共 {len(body_lines)} 行简谱，" + f"{sum(len(r['digits']) for r in rows_sorted if rows_sorted.index(r) not in skip_rows)} 个音符"
        + f"（识别模型 {n_rec} 个，字体模板 {n_tpl} 个）。",
        f"调号 {res_obj.key_text} · 拍号 {res_obj.time_text}"
        + (f" · 速度 {res_obj.bpm:g}" if res_obj.bpm else ""),
    ]
    if skip_rows:
        res_obj.log.append(f"检测到 {len(skip_rows)} 行上下叠写的和弦/多声部，本地模型仅识别单声部旋律，已跳过这些行；"
                           "如需识别和弦，请使用外接视觉模型。")
    if res_obj.title:
        res_obj.log.append(f"标题：{res_obj.title}" + (f"　作者：{res_obj.author}" if res_obj.author else ""))
    res_obj.log.append("提示：本地模型适合清晰的印刷简谱；识别后请在“简谱文本”中核对减时线、八度点和附点。")
    res_obj.debug = {
        "hh": hh,
        "rows": [{"cy": r["cy"], "top": r["top"], "bot": r["bot"], "digits": len(r["digits"]),
                  "dashes": len(r["dashes"]), "bars": len(r["bars"]),
                  "skipped": i in skip_rows} for i, r in enumerate(rows_sorted)],
        "flats": flat_debug,
        "unassigned_dots": len(dots),
    }
    return res_obj


# --------------------------------------------------------------------------- 头部信息解析
_KEY_RE = re.compile(r"1\s*[=＝]\s*([#♯b♭]?)\s*([A-Ga-g])\s*([#♯b♭]?)")
_TIME_RE = re.compile(r"(?<![\d.])(\d{1,2})\s*[/／]\s*(\d{1,2})(?![\d.])")
_NUM_RE = re.compile(r"(\d{2,3})(?!\d)")


def _parse_meta(ocr_items: list[dict], first_row_top: float, hh: float) -> dict:
    out = {"title": "", "author": "", "key": None, "time": None, "bpm": None}
    used: set[int] = set()
    meta_band_ys: list[float] = []

    for idx, it in enumerate(ocr_items):
        t = it["text"]
        if not t:
            continue
        x0, y0, x1, y1 = it["bbox"]
        cy = (y0 + y1) / 2.0
        if "页" in t and ("第" in t or "共" in t):
            used.add(idx)
            continue
        km = _KEY_RE.search(t)
        if km:
            acc = km.group(1) or km.group(3) or ""
            acc = "#" if acc in "#♯" else ("b" if acc in "b♭" else "")
            out["key"] = "1=" + acc + km.group(2).upper()
            used.add(idx)
            meta_band_ys.append(cy)
            continue
        tm = _TIME_RE.search(t)
        if tm and "页" not in t:
            num, den = int(tm.group(1)), int(tm.group(2))
            rest = _TIME_RE.sub("", t).strip()
            if 1 <= num <= 16 and den in (1, 2, 4, 8, 16) and rest == "":
                out["time"] = f"{num}/{den}"
                used.add(idx)
                meta_band_ys.append(cy)
                continue
        if ("♩" in t or "♪" in t or "速" in t or "=" in t or "＝" in t) and "页" not in t:
            m = _NUM_RE.search(t.replace("＝", "="))
            if m:
                v = int(m.group(1))
                if 25 <= v <= 320:
                    out["bpm"] = float(v)
                    used.add(idx)
                    meta_band_ys.append(cy)
                    continue

    # 速度兜底：OCR 没把四分音符符号/等号读出来时，头部区域里孤立的 2-3 位数字按速度处理
    if out["bpm"] is None:
        for idx, it in enumerate(ocr_items):
            if idx in used:
                continue
            t = it["text"].strip()
            x0, y0, x1, y1 = it["bbox"]
            if y1 > first_row_top + 0.1 * hh:
                continue
            if re.fullmatch(r"\d{2,3}", t):
                v = int(t)
                if 25 <= v <= 320:
                    out["bpm"] = float(v)
                    used.add(idx)
                    meta_band_ys.append((y0 + y1) / 2.0)
                    break

    # 候选文字块（中文且位于第一行简谱之上）
    cands = []
    for idx, it in enumerate(ocr_items):
        if idx in used:
            continue
        t = it["text"]
        if not t:
            continue
        x0, y0, x1, y1 = it["bbox"]
        if not any("\u4e00" <= ch <= "\u9fff" for ch in t) and not re.search(r"[A-Za-z]", t):
            continue
        if y1 > first_row_top + 0.1 * hh:
            continue
        if len(t) <= 1 and t in "丨丨|":
            continue
        cands.append({"idx": idx, "text": t.strip(" 丨|"), "y0": y0, "y1": y1, "h": y1 - y0,
                      "cy": (y0 + y1) / 2.0, "x0": x0, "score": it["score"]})

    # 标题：字号最大者；同一行被切成多块时按 x 合并
    if cands:
        title_c = max(cands, key=lambda c: (c["h"], -c["y0"]))
        same_line = [c for c in cands
                     if abs(c["cy"] - title_c["cy"]) <= 0.5 * max(c["h"], title_c["h"])
                     and 0.72 * title_c["h"] <= c["h"] <= 1.32 * title_c["h"]]
        same_line.sort(key=lambda c: c["x0"])
        parts: list[str] = []
        for c in same_line:
            t = c["text"]
            if not t:
                continue
            if parts and parts[-1][-1:].isascii() and t[:1].isascii() and parts[-1][-1:].isalnum() and t[:1].isalnum():
                parts.append(" ")
            parts.append(t)
        out["title"] = "".join(parts)
        for c in same_line:
            used.add(c["idx"])
        cands = [c for c in cands if c["idx"] not in used]

    # 作者：与调号/拍号/速度所在谱头区域同一水平带的文字（速度在调号下方，故按整个谱头带判断）
    if meta_band_ys and cands:
        tol = max(14.0, 0.95 * hh)
        lo = min(meta_band_ys) - tol
        hi = max(meta_band_ys) + tol
        same = [c for c in cands if lo <= c["cy"] <= hi]
        if same:
            same.sort(key=lambda c: c["x0"])
            out["author"] = " ".join(c["text"] for c in same if c["text"])
        else:
            out["author"] = ""
    elif cands:
        # 没有可参照的乐理信息行时，取离乐谱最近的一块文字作为作者/来源
        cands.sort(key=lambda c: -c["y0"])
        out["author"] = cands[0]["text"] if cands else ""

    out["title"] = re.sub(r"\s+", " ", out["title"]).strip()
    out["author"] = re.sub(r"\s+", " ", out["author"]).strip()
    return out