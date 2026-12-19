# -*- coding: utf-8 -*-
"""内置自检（供打包后的 exe 用 `--selftest` 验证核心链路是否完整）。"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import traceback


def run_selftest(out_path: str | None = None) -> int:
    import json
    res: dict = {"ok": False, "checks": {}, "frozen": bool(getattr(sys, "frozen", False)),
                 "python": sys.version.split()[0], "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    tmp = tempfile.mkdtemp(prefix="jp_selftest_")

    def rec(name: str, fn):
        try:
            t0 = time.time()
            val = fn()
            res["checks"][name] = {"ok": True, "elapsed": round(time.time() - t0, 2), "detail": val}
            return val
        except Exception as e:
            res["checks"][name] = {"ok": False, "error": f"{type(e).__name__}: {e}",
                                   "trace": traceback.format_exc().splitlines()[-4:]}
            return None

    from .demo import DEMO_MOLI

    holder = {}

    def c_parse():
        from .jianpu_text import parse_jianpu_text, score_to_text
        sc = parse_jianpu_text(DEMO_MOLI)
        holder["score"] = sc
        tx = score_to_text(sc, "multi")
        return {"tracks": len(sc.tracks), "notes": sum(len(t.notes) for t in sc.tracks), "text_len": len(tx)}

    rec("core.parse_dsl", c_parse)

    def c_layout():
        from .layout import layout_score, options_from_preset
        sc = holder["score"]
        out = {}
        for preset in ("经典", "雅致", "现代", "简约", "夜色"):
            opts = options_from_preset(preset)
            lay = layout_score(sc, opts, "multi")
            out[preset] = len(lay.pages)
        holder["opts"] = options_from_preset("经典")
        holder["layout"] = layout_score(sc, holder["opts"], "multi")
        return out

    rec("render.layout_5_presets", c_layout)

    def c_export():
        from .renderer import export_pdf, export_png, export_svg
        lay, opts = holder["layout"], holder["opts"]
        png = os.path.join(tmp, "selftest.png")
        files = export_png(lay, opts, png, 1.6)
        holder["png"] = files[0]
        pdf = export_pdf(lay, opts, os.path.join(tmp, "selftest.pdf"))
        svg = export_svg(lay, opts, os.path.join(tmp, "selftest.svg"))
        return {"png": [os.path.getsize(f) for f in files], "pdf": os.path.getsize(pdf),
                "svg": [os.path.getsize(f) for f in svg]}

    rec("render.export_png_pdf_svg", c_export)

    def c_midi():
        from .midi_io import export_midi, load_midi
        sc = holder["score"]
        mid = os.path.join(tmp, "selftest.mid")
        export_midi(sc, mid, mode="multi", selected_only=True)
        back = load_midi(mid)
        holder["score"] = back
        return {"tracks": len(back.tracks), "title": back.title, "bpm": back.bpm}

    rec("midi.roundtrip", c_midi)

    def c_ocr():
        from .ocr_local import recognize_local
        r = recognize_local(holder["png"])
        holder["ocr"] = r
        return {"title": r.title, "author": r.author, "key": r.key_text, "time": r.time_text,
                "bpm": r.bpm, "lines": len(r.body_lines), "first": r.body_lines[0] if r.body_lines else ""}

    rec("ocr_local.model_and_recognize", c_ocr)

    def c_player():
        from .player import PlaybackEngine
        eng = PlaybackEngine()
        devs = eng.midi.list_devices()
        eng.close()
        return {"devices": devs[:6]}

    rec("player.list_devices", c_player)

    all_ok = all(v.get("ok") for v in res["checks"].values()) and len(res["checks"]) >= 6
    res["ok"] = bool(all_ok)
    res["tmp"] = tmp
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception:
            pass
    else:
        try:
            print(text)
        except Exception:
            pass
    return 0 if res["ok"] else 1