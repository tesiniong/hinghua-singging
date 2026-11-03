#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把整頁裁成「數行一條」的圖，給 Claude 子代理看圖轉寫／校正 kraken 草稿。

  make_strips.py --pages 1194 1200-1210            → WORK/claude_strips/<page>/strip_NN.png + manifest.json
  make_strips.py --pages 1194 --split2x            → 每行切成左右兩半、放大 2 倍（符號更清楚，token 約兩倍）

行框與 recognize.py 完全相同（page_lines + erase_rule + tight_crop, pad 8），所以 manifest 裡每行附的
kraken_text（取自 recognized/<page>.json 同一 idx）一定對得上圖。頁眉／頁腳／首字放大行照樣切出來，
manifest 標記 header/footer/dropcap，後處理時再決定要不要用。
"""
import argparse, json, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _paths import PUBLIC  # noqa: E402
from common import WORK, erase_rule, page_lines, tight_crop  # noqa: E402

FONT = None
for cand in ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"]:
    if Path(cand).exists():
        FONT = ImageFont.truetype(cand, 36); break
FONT = FONT or ImageFont.load_default()


def expand_pages(specs):
    out = []
    for s in specs:
        if "-" in s:
            a, b = s.split("-"); out.extend(f"{i:04d}" for i in range(int(a), int(b) + 1))
        else:
            out.append(f"{int(s):04d}")
    return out


def halves(im):
    a = np.asarray(im) < 128; ink = a.sum(axis=0); w = im.width; lo, hi = int(w * 0.4), int(w * 0.6)
    zero = np.where(ink[lo:hi] == 0)[0]
    cut = lo + (zero[len(zero) // 2] if len(zero) else int(np.argmin(ink[lo:hi])))
    return im.crop((0, 0, cut + 8, im.height)), im.crop((cut - 8, 0, w, im.height))


def page_crops(page, pad=8):
    im = Image.open(PUBLIC / "images" / f"{page}.webp").convert("L")
    boxes, rx = page_lines(page, im)
    im = erase_rule(im, rx)
    rec_path = WORK / "recognized" / f"{page}.json"
    rec = json.load(open(rec_path, encoding="utf-8")) if rec_path.exists() else None
    if isinstance(rec, dict):
        rec = rec["lines"]
    if rec is not None and len(rec) != len(boxes):
        raise SystemExit(f"{page}: recognized/{page}.json 有 {len(rec)} 行，page_lines 現在切出 {len(boxes)} 行；先重跑 recognize.py")
    out = []
    for i, b in enumerate(boxes):
        crop = tight_crop(im, b["x0"], b["y0"] - pad, b["x1"], b["y1"] + pad)
        meta = {"idx": b["idx"], "line_no": i + 1, "col": b["col"], "dropcap": bool(b["dropcap"]),
                "header": bool(b["header"]), "footer": bool(b["footer"]), "straddle": bool(b["straddle"]),
                "box": [int(b["x0"]), int(b["y0"]), int(b["x1"]), int(b["y1"])]}
        if rec is not None:
            meta["kraken_text"] = rec[i]["text"]; meta["kraken_conf"] = rec[i].get("conf"); meta["kraken_conf_min"] = rec[i].get("conf_min")
        out.append((meta, crop))
    return out


def build(page, per, split2x, outdir):
    d = outdir / page; d.mkdir(parents=True, exist_ok=True)
    items = page_crops(page)
    cd = WORK / "claude_crops" / page; cd.mkdir(parents=True, exist_ok=True)
    for meta, crop in items:
        img = cd / f"{page}_{meta["line_no"]:03d}.png"
        crop.save(img); meta["img"] = str(img)
    manifest = []
    for s in range(0, len(items), per):
        chunk = items[s:s + per]; rows = []
        for meta, crop in chunk:
            if split2x:
                L, R = halves(crop)
                rows.append((meta, "a", L.resize((L.width * 2, L.height * 2), Image.LANCZOS)))
                rows.append((meta, "b", R.resize((R.width * 2, R.height * 2), Image.LANCZOS)))
            else:
                rows.append((meta, "", crop))
        w = max(r[2].width for r in rows) + 200; h = sum(r[2].height + 16 for r in rows) + 16
        strip = Image.new("L", (w, h), 255); dr = ImageDraw.Draw(strip); y = 8
        for meta, part, im in rows:
            dr.text((8, y + im.height // 2 - 18), f"{meta["line_no"]:02d}{part}", fill=0, font=FONT)
            dr.line((190, y, 190, y + im.height), fill=0, width=2); strip.paste(im, (200, y)); y += im.height + 16
        name = f"strip_{s // per + 1:02d}.png"; strip.save(d / name)
        manifest.append({"strip": name, "lines": [dict(meta, id=f"{page}_{meta["line_no"]:03d}") for meta, _ in chunk]})
    json.dump(manifest, open(d / "manifest.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return len(items), len(manifest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", nargs="+", required=True)
    ap.add_argument("--per", type=int, default=None, help="每條幾行（預設 8；--split2x 時預設 2）")
    ap.add_argument("--split2x", action="store_true")
    ap.add_argument("-o", "--out", default=str(WORK / "claude_strips"))
    a = ap.parse_args()
    per = a.per or (2 if a.split2x else 8)
    for p in expand_pages(a.pages):
        n, k = build(p, per, a.split2x, Path(a.out))
        print(f"{p}: {n} lines → {k} strips", flush=True)


if __name__ == "__main__":
    main()
