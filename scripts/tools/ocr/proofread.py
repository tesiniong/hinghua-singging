#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用模型辨識已錄入經文所在的頁面，逐節與 rom.txt 正本比對，產生附掃描裁切圖的校對報告。

  proofread.py [--book Genesis] [--no-images]
  → WORK/recognized/proofread.html（含裁圖）與 proofread.md（摘要）

差異分為：A 疑似正本錯誤（正本的音節在語料中罕見、OCR 的常見）、B 兩者皆常見需判斷、
C 多半是 OCR 錯（OCR 的音節罕見）、D 標點與空格。OCR 明顯切錯節的不比對，另列。
前置：recognize.py 已產生相關頁面的 WORK/recognized/<page>.json。
"""

import argparse
import base64
import collections
import difflib
import html
import io
import json
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _paths import PUBLIC  # noqa: E402
from assemble import Assembler, han_syllables, load_han_verses, observe_page, pages_for, syllables  # noqa: E402
from common import (BOOKS, WORK, as_printed, clusters, smallcap_normal_first, load_errata, load_page_map, load_rom_verses,  # noqa: E402
                    nfc, nfd, page_lines)

MARKS = {"̤": "下加兩點", "̍": "上直線", "̄": "長音符", "̂": "揚抑符", "́": "尖音符", "ⁿ": "鼻化"}


def token_at(cl, i):
    """叢集列表中第 i 個叢集所屬的音節（以空格、連字號、標點為界）。"""
    def is_sep(c):
        return c[0] in " -" or not (c[0].isalnum() or c[0] == "ⁿ")
    if i >= len(cl) or is_sep(cl[i]):
        return ""
    a = i
    while a > 0 and not is_sep(cl[a - 1]):
        a -= 1
    b = i
    while b < len(cl) and not is_sep(cl[b]):
        b += 1
    return nfc("".join(cl[a:b])).lower()


def diff_verse(ocr, gt):
    """回傳差異列表 [(ocr 片段, 正本片段, 正本叢集起訖, OCR 叢集起訖, 類別)]。"""
    ca, ba = clusters(ocr)
    cb, bb = clusters(gt)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ba, bb, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                x, y = ca[i1 + k], cb[j1 + k]
                if x != y:
                    out.append((x, y, (j1 + k, j1 + k + 1), (i1 + k, i1 + k + 1), "符號"))
            continue
        a, b = "".join(ca[i1:i2]), "".join(cb[j1:j2])
        if all(c in " -" for c in a + b):
            kind = "空格"
        elif all(not (c.isalnum() or c == "ⁿ") and not unicodedata.combining(c) for c in a + b):
            kind = "標點"
        else:
            kind = "字母"
        out.append((a, b, (j1, j2), (i1, i2), kind))
    return out


def classify(item, cl_ocr, cl_gt, freq):
    a, b, (j1, j2), (i1, i2), kind = item
    if kind in ("標點", "空格"):
        return "D"
    if len(a) >= 8 or len(b) >= 8:
        return "S"  # 整段多出或缺少：切節或漏行的問題，不是打字錯
    tg = token_at(cl_gt, j1 if j1 < len(cl_gt) else len(cl_gt) - 1)
    to = token_at(cl_ocr, i1 if i1 < len(cl_ocr) else len(cl_ocr) - 1)
    fg, fo = freq.get(tg, 0), freq.get(to, 0)
    if fo <= 1:
        return "C"
    if fg <= 1:
        return "A"
    return "B"


VISIBLE_SPACE = "␣"  # 標記裡的空格改印成這個，只差空格的差異才看得見；apply_proofread.py 讀回時換回空格


def mark_text(cl, spans, tag="mark"):
    """把差異處用 <mark> 標出；標記裡的空格印成 ␣。"""
    spans = sorted(spans)
    out, pos = [], 0
    for a, b in spans:
        a, b = max(a, pos), max(b, a)
        out.append(html.escape(nfc("".join(cl[pos:a]))))
        out.append(f"<{tag}>{html.escape(nfc(''.join(cl[a:b]))).replace(' ', VISIBLE_SPACE)}</{tag}>")
        pos = b
    out.append(html.escape(nfc("".join(cl[pos:]))))
    return "".join(out)


# ---------- 裁圖 ----------

def letters(s):
    return sum(1 for c in nfd(s) if c.isalpha())


def line_index(plist, recs, lines_by_key):
    """各頁經文行依閱讀順序（頁、欄、由上到下）排成一列，供 verse_refs 找相鄰行。
    只收 assemble 會讀的行（observe_page 有產生觀察的）與有節用到的行：頁眉頁碼不一定有標記
    （1160 的「TA̍I. 8: ē.」），要用 assemble 同一套雜訊判斷排除。另記下章標題所在的行。"""
    used = {r for refs in lines_by_key.values() for r in refs}
    seq, heads = [], set()
    for p in plist:
        obs = observe_page(recs[p])
        read = {o["line"] for o in obs}
        heads |= {(p, o["line"]) for o in obs if o["kind"] == "head"}
        seq.extend((p, i) for i in range(len(recs[p]["lines"])) if i in read or (p, i) in used)
    return {"seq": seq, "pos": {r: k for k, r in enumerate(seq)}, "heads": heads}


def verse_refs(refs, index, items, n_gt):
    """一節要裁的行。assemble 只記下 OCR 讀到這節文字的行，所以：
    1. 依閱讀順序排好、去重；同一節兩行之間漏掉的行（至多 2 行）補回。
    2. OCR 比正本少了節尾的字（「lē?」「kṳ̍.」這類印在下一行、下一節節號前面的短詞，OCR 沒讀到
       或切給了下一節）時，補上下一行（章標題行不補）。"""
    seq, pos = index["seq"], index["pos"]
    ks = sorted({pos[r] for r in refs if r in pos})
    if not ks:
        return list(dict.fromkeys(refs))
    out = [ks[0]]
    for k in ks[1:]:
        if k - out[-1] <= 3:
            out.extend(range(out[-1] + 1, k))
        out.append(k)
    if any(j2 == n_gt and letters(b) > letters(a) for a, b, (j1, j2), _, _ in items) \
            and out[-1] + 1 < len(seq) and seq[out[-1] + 1] not in index["heads"]:
        out.append(out[-1] + 1)
    return [seq[k] for k in out]


def restore_erased(dark, erased, rx, pitch, reach=60, near=15):
    """erase_rule 塗白的地方，凡是文字就還原。欄線偵測偏到文字邊上的頁（0021、0023 等），erase_rule
    會吃掉行尾的字母與標點（創世記 13:18 的逗號、16:2 的句號）。
    先還原「不高（欄線貫穿上下）、只被塗掉一部分」的連通塊：erase_rule 整段塗白，欄線的虛線段整塊消失，
    被切到的是伸進塗白範圍的字；再還原離已還原的字 near px 內、整塊被塗掉的矮連通塊（字旁的標點）。
    欄線位置正確的頁沒有被切到的字，什麼都不還原。回傳還原用的遮罩。"""
    from scipy import ndimage
    x0, x1 = max(0, rx - reach), min(dark.shape[1], rx + reach)
    d, vis = dark[:, x0:x1], erased[:, x0:x1]
    lost = d & ~vis
    keep = np.zeros_like(dark)
    if not lost.any():
        return keep
    lab, _ = ndimage.label(d, structure=np.ones((3, 3)))
    objs = ndimage.find_objects(lab)
    short = [k for k in np.unique(lab[lost]) if k and objs[k - 1][0].stop - objs[k - 1][0].start <= 1.2 * pitch]
    cut = {k for k in short if (vis[objs[k - 1]] & (lab[objs[k - 1]] == k)).any()}
    back = np.isin(lab, sorted(cut)) if cut else np.zeros_like(d)
    todo = [k for k in short if k not in cut]
    for _ in range(3):
        rest = []
        for k in todo:
            ys, xs = objs[k - 1]
            ya, yb = max(0, ys.start - int(0.3 * pitch)), ys.stop + int(0.3 * pitch)
            if back[ya:yb, max(0, xs.start - near):xs.stop + near].any():
                back[ys, xs] |= lab[ys, xs] == k
            else:
                rest.append(k)
        if len(rest) == len(todo):
            break
        todo = rest
    keep[:, x0:x1] = ndimage.binary_dilation(back, iterations=1)  # 連同字邊的灰階
    return keep


def attached_end(ink, y0, y1, x, step, gap, limit):
    """從 x 往 step 方向走至多 limit px，跨過不超過 gap px 的白隙，回傳最後一個有墨的直欄（行尾標點、行首引號）。"""
    band = ink[y0:y1]
    last, white, cur = x, 0, x
    while abs(cur - x) < limit:
        cur += step
        if cur < 0 or cur >= band.shape[1]:
            break
        if band[:, cur].any():
            last, white = cur, 0
        else:
            white += 1
            if white > gap:
                break
    return last


def page_geometry(page):
    """crop_lines 用的整頁資料：灰階圖（欄線已塗白、誤塗的文字已還原）與 recognized/<page>.json 逐行對應的行框。"""
    from PIL import Image
    from common import erase_rule
    im = Image.open(PUBLIC / "images" / f"{page}.webp").convert("L")
    boxes, rx = page_lines(page, im)
    rec = json.load(open(WORK / "recognized" / f"{page}.json", encoding="utf-8"))
    # recognize.py 依 page_lines 的順序逐框寫出，行序就是對應關係（補回的行 idx 都是空的，不能拿 idx 當鍵）。
    # 之後行框若有變動（行數或欄不同），退回同欄裡 y 最近的框。
    if len(boxes) == len(rec["lines"]) and all(b["col"] == ln["col"] and b["idx"] == ln["idx"]
                                               for b, ln in zip(boxes, rec["lines"])):
        by_line = list(boxes)
    else:
        by_line = [min((b for b in boxes if b["col"] == ln["col"]), key=lambda b: abs(b["y"] - ln["y"]), default=None)
                   for ln in rec["lines"]]
    gray = np.asarray(im)
    dark = gray < 128
    shown = np.array(erase_rule(im, rx))
    ys = {c: sorted(b["y"] for b in boxes if b["col"] == c and not (b["dropcap"] or b["header"] or b["footer"])) for c in (0, 1)}
    gaps = sorted(y1 - y0 for c in (0, 1) for y0, y1 in zip(ys[c], ys[c][1:]))
    pitch = gaps[len(gaps) // 2] if gaps else 100
    back = restore_erased(dark, shown < 128, rx, pitch)
    shown[back] = gray[back]
    return {"img": shown, "boxes": by_line}


SPILL_GAP, SPILL_WIDTH = 15, 25  # 靠欄線那側貼著框緣、離本欄文字 ≥ 15 px 的窄墨塊：沒塗掉的欄線虛線段，或欄線偵測偏掉時鄰欄的行尾
FAR_GAP, FAR_WIDTH = 150, 60  # 外側離其餘墨跡 ≥ 150 px 的窄東西是頁框點線（創世記 13:8 約 260 px）；詩體凸排的節號離字 ≤ 80 px


def clusters_x(xs, gap):
    """排好的直欄座標分成塊：相鄰兩欄相差 ≤ gap 算同一塊。回傳 [[起, 迄], …]。"""
    out = []
    for x in xs:
        if out and x - out[-1][1] <= gap:
            out[-1][1] = x
        else:
            out.append([x, x])
    return out


def crop_run(geo, lines, pad=8, margin=12):
    """同頁同欄連續幾行裁成一塊。上下取這幾行行框的範圍，左右取行框內的墨跡範圍（舊作法），再修兩側：
    - 外側（左欄左邊、右欄右邊）：行框可能拉到頁緣，離其餘墨跡很遠的窄東西（頁框點線）不算。
    - 靠欄線那側：行框止於欄線 ± 2 px。欄線偵測偏到文字邊上的頁（0021、0023），行尾標點在框外，
      墨跡貼著框緣時就沿相連的墨往外走（白隙 ≤ 6 px、至多 30 px）；框緣附近幾乎每列都有墨的直欄是
      欄線殘段（erase_rule 只塗 rx ± 15 px，粗而斜的欄線會剩一截，例如 0828），塗白、不往那裡走。
    界外一律塗白。"""
    img = geo["img"]
    h, w = img.shape
    bs = [geo["boxes"][i] for i in lines if geo["boxes"][i]]
    col = bs[0]["col"]
    y0, y1 = int(max(0, min(b["y0"] for b in bs) - pad)), int(min(h, max(b["y1"] for b in bs) + pad))
    bx0, bx1 = int(max(0, min(b["x0"] for b in bs))), int(min(w - 1, max(b["x1"] for b in bs)))
    # 左右界的判斷連同上下各兩行一起看：只有一兩行時，行內的字距會被當成空隙，行尾的單字母詞（i、ē）
    # 會像鄰欄的行尾那樣被丟掉。裁的還是這幾行。
    body = sorted((b for b in geo["boxes"] if b and b["col"] == col
                   and not (b["dropcap"] or b["header"] or b["footer"] or b.get("straddle"))), key=lambda b: b["y"])
    ks = [k for k, b in enumerate(body) if min(x["y"] for x in bs) <= b["y"] <= max(x["y"] for x in bs)]
    ctx = bs + (body[max(0, ks[0] - 2):ks[-1] + 3] if ks else [])
    cy0, cy1 = int(max(0, min(b["y0"] for b in ctx) - pad)), int(min(h, max(b["y1"] for b in ctx) + pad))
    blk = img[cy0:cy1] < 128
    edge = bx1 if col == 0 else bx0
    za, zb = max(0, edge - 20), min(w, edge + 31)
    core = np.zeros(w, bool)
    core[za:zb] = blk[:, za:zb].mean(axis=0) >= 0.7
    rule = core.copy()
    for k in range(1, 4):  # 連同欄線邊緣較淡的直欄
        rule[k:] |= core[:-k]
        rule[:-k] |= core[k:]
    blk[:, rule] = False
    rows = np.zeros(cy1 - cy0, bool)
    for b in ctx:
        rows[int(max(0, b["y0"])) - cy0:int(min(h, b["y1"])) - cy0] = True
    xs = np.flatnonzero(blk[rows, bx0:bx1 + 1].sum(axis=0) >= 3) + bx0
    if not len(xs):
        return img[y0:y1, bx0:bx1 + 1].copy()
    groups = clusters_x(xs, FAR_GAP)
    while len(groups) > 1 and groups[0 if col == 0 else -1][1] - groups[0 if col == 0 else -1][0] <= FAR_WIDTH:
        groups.pop(0 if col == 0 else -1)
    xs = xs[(xs >= groups[0][0]) & (xs <= groups[-1][1])]
    fine = clusters_x(xs, 6)
    k = -1 if col == 0 else 0  # 靠欄線那側的墨塊
    if len(fine) > 1 and abs(fine[k][1 if col == 0 else 0] - edge) <= 6:
        nb = fine[k - 1] if col == 0 else fine[1]
        gap = fine[k][0] - nb[1] if col == 0 else nb[0] - fine[k][1]
        if gap >= SPILL_GAP and fine[k][1] - fine[k][0] <= SPILL_WIDTH:
            fine.pop(k)  # 鄰欄的行尾
            edge = None
    left, right = fine[0][0], fine[-1][1]
    if edge is not None and col == 0 and right >= edge - 6:
        right = attached_end(blk, y0 - cy0, y1 - cy0, right, 1, 6, 30)
    if edge is not None and col == 1 and left <= edge + 6:
        left = attached_end(blk, y0 - cy0, y1 - cy0, left, -1, 6, 30)
    for b in bs:
        if b["dropcap"]:
            left = min(left, int(b["x0"]))
    xa, xb = max(0, left - margin), min(w, right + margin + 1)
    out = img[y0:y1, xa:xb].copy()
    out[:, rule[xa:xb]] = 255
    out[:, :left - xa] = 255
    out[:, right + 1 - xa:] = 255
    return out


def crop_lines(page_cache, refs, width=700):
    """把一節用到的行裁下來疊成一張圖，回傳 PNG 的 base64。refs 是 [(頁, recognized 行序), …]，依閱讀順序。
    同頁同欄相鄰的行裁成一塊，各塊用同一個縮放比例（窄的塊不會被放大）。"""
    from PIL import Image
    runs = []
    for page, line_no in dict.fromkeys(refs):
        if page not in page_cache:
            page_cache[page] = page_geometry(page)
        geo = page_cache[page]
        b = geo["boxes"][line_no] if line_no < len(geo["boxes"]) else None
        if not b:
            continue
        last = runs[-1] if runs else None
        if last and last[0] == page and geo["boxes"][last[1][-1]]["col"] == b["col"] and 0 < line_no - last[1][-1] <= 3:
            last[1].extend(range(last[1][-1] + 1, line_no + 1))
        else:
            runs.append((page, [line_no]))
    blocks = [crop_run(page_cache[p], ls) for p, ls in runs]
    if not blocks:
        return ""
    scale = min(width / max(b.shape[1] for b in blocks), 1.0)
    full = round(max(b.shape[1] for b in blocks) * scale)
    ims = [Image.fromarray(b).resize((max(1, round(b.shape[1] * scale)), max(1, round(b.shape[0] * scale))), Image.LANCZOS)
           for b in blocks]
    canvas = Image.new("L", (full, sum(r.height for r in ims) + 6 * (len(ims) - 1)), 160)
    y = 0
    for r in ims:
        canvas.paste(255, (0, y, full, y + r.height))
        canvas.paste(r, (0, y))
        y += r.height + 6
    buf = io.BytesIO()
    canvas.save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", help="只處理這卷（英文書名）")
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--img-cats", default="AB", help="哪些類附掃描裁圖（預設 AB；例如 D 只替標點空格差異附圖）")
    ap.add_argument("--rom", help="正本來源；預設用 git HEAD 的 data/rom.txt，避免比到 OCR 自己填進去的經文")
    ap.add_argument("--out", help="輸出 HTML 路徑（預設 WORK/recognized/proofread.html 或 proofread_<書>.html；摘要 .md 寫在旁邊）")
    args = ap.parse_args()
    pm, pages = load_page_map()
    if args.rom:
        filled = load_rom_verses(args.rom)
    else:
        import subprocess, tempfile
        from _paths import ROOT
        txt = subprocess.run(["git", "-C", str(ROOT), "show", "HEAD:data/rom.txt"], capture_output=True, text=True, check=True).stdout
        tmp = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        tmp.write(txt)
        tmp.close()
        filled = load_rom_verses(tmp.name)
    errata = load_errata()
    freq = collections.Counter(s.lower() for verses in filled.values() for t in verses.values() for s in syllables(t))
    rows, skipped, missing_pages = [], [], []
    stats = collections.Counter()
    page_cache = {}
    for eng, verses in filled.items():
        if args.book and eng != args.book:
            continue
        chapters = sorted({c for c, _ in verses})
        plist = pages_for(pm, pages, eng, chapters)
        plist = [p for p in plist if (WORK / "recognized" / f"{p}.json").exists() or missing_pages.append((eng, p))]
        if not plist:
            continue
        han = load_han_verses(eng)
        asm = Assembler(eng, {k: han_syllables(v) for k, v in han.items()})
        recs = {}
        for p in plist:
            rec = recs[p] = json.load(open(WORK / "recognized" / f"{p}.json", encoding="utf-8"))
            i = pages.index(p)
            nxt = pm[pages[i + 1]] if i + 1 < len(pages) else None
            next_start = (nxt["chapter"], nxt["verse"]) if nxt and nxt["book_english"] == eng else (10**6, 1)
            asm.feed_page(p, rec, (pm[p]["chapter"], pm[p]["verse"]), next_start)
        index = line_index(plist, recs, asm.lines)
        for key in sorted(verses):
            ocr = asm.verse_text(key)
            if ocr and key[1] == 1:
                ocr = smallcap_normal_first(ocr)  # 章首小型大寫照印（IO̤H），正本寫 Io̤h
            gt = verses[key]
            printed = as_printed(eng, key, gt, errata)  # 勘誤表列出的地方：OCR 讀成印法或規範寫法都算對
            if printed != gt and ocr and len(diff_verse(ocr, printed)) < len(diff_verse(ocr, gt)):
                gt = printed
            stats["verses"] += 1
            if not ocr or abs(len(nfd(ocr)) - len(nfd(gt))) > max(6, 0.25 * len(nfd(gt))):
                skipped.append((eng, key, len(nfd(ocr)), len(nfd(gt))))
                stats["skipped"] += 1
                continue
            items = diff_verse(ocr, gt)
            if not items:
                stats["identical"] += 1
                continue
            cl_o, _ = clusters(ocr)
            cl_g, _ = clusters(gt)
            cats = [classify(it, cl_o, cl_g, freq) for it in items]
            for c in cats:
                stats["item_" + c] += 1
            if "S" in cats:
                skipped.append((eng, key, len(nfd(ocr)), len(nfd(gt))))
                stats["skipped"] += 1
                continue
            best = min(cats)  # A < B < C < D
            stats["verse_" + best] += 1
            rows.append({"book": eng, "key": key, "cat": best, "items": items, "cats": cats, "ocr": ocr, "gt": gt,
                         "refs": verse_refs(asm.lines.get(key, []), index, items, len(cl_g)),
                         "cl_o": cl_o, "cl_g": cl_g})
    rows.sort(key=lambda r: (r["cat"], r["book"], r["key"]))
    # ---------- HTML ----------
    parts = ["<!doctype html><meta charset='utf-8'><title>羅馬字正本校對</title>",
             "<style>body{font-family:'DejaVu Sans',sans-serif;max-width:1100px;margin:auto;padding:1em}"
             "table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:6px;vertical-align:top}"
             "mark{background:#ffd54f}mark:empty::before{content:'‸';color:#c62828}"
             "img{max-width:100%;border:1px solid #999}.cat{font-weight:bold}"
             "tr.A td:first-child{border-left:6px solid #d32f2f}tr.B td:first-child{border-left:6px solid #f9a825}"
             "tr.C td:first-child{border-left:6px solid #9e9e9e}tr.D td:first-child{border-left:6px solid #90caf9}</style>",
             "<h1>羅馬字正本校對報告</h1>",
             f"<p>比對 {stats['verses']} 節：完全一致 {stats['identical']}，有差異 {len(rows)}，OCR 切節失敗未比對 {stats['skipped']}。</p>",
             "<p><b>A</b> 疑似正本打錯（正本的音節在全部正本中只出現這一次，OCR 的寫法常見）："
             f"{stats['verse_A']} 節；<b>B</b> 兩種寫法都常見，需看圖判斷：{stats['verse_B']} 節；"
             f"<b>C</b> 多半是 OCR 錯：{stats['verse_C']} 節；<b>D</b> 只差標點或空格：{stats['verse_D']} 節。</p>",
             "<p>每列標出差異處：上為正本（rom.txt），下為 OCR；標記裡的 ␣ 是空格，‸ 是另一邊多出東西的位置。"
             "圖是該節所在的掃描行（含節尾所在的那一行）。</p>",
             "<table><tr><th>類</th><th>章節</th><th>正本 ／ OCR</th><th>差異（OCR → 正本）</th><th>掃描</th></tr>"]
    for r in rows:
        eng, (c, v) = r["book"], r["key"]
        diffs = "<br>".join(f"[{cat}] 「{html.escape(nfc(a))}」→「{html.escape(nfc(b))}」"
                            for (a, b, _, _, kind), cat in zip(r["items"], r["cats"]))
        img = ""
        if not args.no_images and r["cat"] in args.img_cats and r["refs"]:
            data = crop_lines(page_cache, r["refs"])
            if data:
                img = f"<img src='data:image/png;base64,{data}'>"
        parts.append(f"<tr class='{r['cat']}'><td class='cat'>{r['cat']}</td><td>{BOOKS[eng]['han']}<br>{c}:{v}</td>"
                     f"<td>{mark_text(r['cl_g'], [it[2] for it in r['items']])}<br><span style='color:#555'>"
                     f"{mark_text(r['cl_o'], [it[3] for it in r['items']])}</span></td><td>{diffs}</td><td>{img}</td></tr>")
    parts.append("</table>")
    if skipped:
        parts.append("<h2>OCR 切節失敗，未比對</h2><p>" + "，".join(f"{BOOKS[e]['han']} {c}:{v}" for e, (c, v), _, _ in skipped) + "</p>")
    if missing_pages:
        parts.append("<h2>尚未辨識的頁面</h2><p>" + "，".join(f"{e} {p}" for e, p in missing_pages) + "</p>")
    out = Path(args.out) if args.out else WORK / "recognized" / (f"proofread_{args.book}.html" if args.book else "proofread.html")
    out.write_text("\n".join(parts), encoding="utf-8")
    md = [f"# 羅馬字正本校對摘要", "", f"比對 {stats['verses']} 節：完全一致 {stats['identical']}，有差異 {len(rows)}，未比對 {stats['skipped']}。", "",
          f"- A 疑似正本打錯：{stats['verse_A']} 節（{stats['item_A']} 處）", f"- B 需看圖判斷：{stats['verse_B']} 節（{stats['item_B']} 處）",
          f"- C 多半是 OCR 錯：{stats['verse_C']} 節（{stats['item_C']} 處）", f"- D 標點空格：{stats['verse_D']} 節（{stats['item_D']} 處）", "",
          "| 類 | 章節 | OCR → 正本 |", "|---|---|---|"]
    for r in rows:
        if r["cat"] in ("A", "B"):
            eng, (c, v) = r["book"], r["key"]
            md.append(f"| {r['cat']} | {BOOKS[eng]['han']} {c}:{v} | " + "；".join(f"「{nfc(a)}」→「{nfc(b)}」" for a, b, _, _, _ in r["items"]) + " |")
    out.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"{out}  verses={stats['verses']} identical={stats['identical']} A={stats['verse_A']} B={stats['verse_B']} C={stats['verse_C']} D={stats['verse_D']} skipped={stats['skipped']} missing_pages={len(missing_pages)}")


if __name__ == "__main__":
    main()
