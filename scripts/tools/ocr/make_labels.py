#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 PaddleOCR 的零樣本輸出對齊 rom.txt，為行圖自動產生帶符號的訓練標籤。

只處理 rom.txt 已有經文的頁面。輸出：
  WORK/labels/auto_labels.json    自動標籤 [{img, page, book, text, ocr, ned}]
  WORK/labels/manual_clean.json   前次人工標註的清理結果（附狀態）

加 --page-crops 則改用整頁圖依合併行框裁切（與辨識時相同的裁法），輸出
  WORK/pagecrops/、labels/auto_labels_pages.json、labels/manual_pages.json
再加 --from-recognized 則不跑 PaddleOCR，改拿 recognize.py 已產生的辨識結果來對齊
（模型比 PaddleOCR 準，能對上更多行），輸出 labels/auto_labels_pages_recognized.json
相鄰兩行之間有缺字而不收的行記在 labels/gap_events.json
"""

import glob
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (GAP, LINE_IMAGES, SEG_JSON, WORK, as_printed, base, capital_tone_printed, clusters, lev,  # noqa: E402
                    load_errata, load_page_map, load_rom_verses, nfc, nfd, page_text_for, semi_global, smallcap_first, snap)

MANUAL = SEG_JSON.parents[1] / "data" / "manual_labels.json"  # 前次專案的人工標註（buc_ocr/data/）
MAX_NED = 0.3
MIN_LEN = 8


def ocr_lines(paths):
    from paddleocr import TextRecognition
    model = TextRecognition(model_name="latin_PP-OCRv5_mobile_rec")
    out = []
    for i in range(0, len(paths), 64):
        for r in model.predict(input=paths[i:i + 64], batch_size=64):
            d = r.json["res"] if hasattr(r, "json") else r
            out.append(d.get("rec_text", ""))
    return out


CAP_SYL = re.compile("[AEOU]\u0324?[\u0301\u0302\u0304\u030d][aeiou][a-z\u0300-\u036fⁿ]*")


def printed_capitals(label, ocr):
    """正本照規範寫大寫母音上的調符（A̍i），原書有時印在後面的小寫母音上（Ai̍），而且不固定。
    對齊用的 OCR 在這行讀到的正是後者、且沒有讀到前者時，標籤照印（模型是用規範寫法訓練的，
    它還讀成印在 i 上，多半圖上真的這樣印）。"""
    o = nfc(ocr)
    for syl in {nfc(m) for m in CAP_SYL.findall(nfd(label))}:
        p = capital_tone_printed(syl)
        if p and p in o and syl not in o:
            label = label.replace(syl, p)
    return label


MAX_GAP = 24  # 相鄰兩行標籤之間空出的字，超過這麼多個去符號字元就不是漏讀短詞（多半是整行沒有框），不處理


def align_page(page, eng, text, imgs, ocr, cols=None, events=None):
    """把每行的 OCR 輸出對齊到整頁文字，切出標籤。

    cols 給每行所在的欄時，同欄相鄰兩行的標籤之間若空出一段（對齊用的 OCR 漏讀了行尾或行首的短詞），
    這兩行都不收。以前一律補到前一行行尾，但漏的常是下一行的行首（0826 的 lē?、0017 的 i,）：
    前一行的標籤多了圖上沒有的字、下一行少了圖上有的字。測試頁的標籤也是這樣產生的，所以連評估都會錯。
    也試過用模型的 CTC 機率判斷歸屬，但模型在訓練頁上背了錯的標籤，對漏掉的字非常有把握地判「不存在」。
    events 給 list 時，每一處缺口記一筆（page、兩行的圖名、缺字）。
    """
    cl, pb = clusters(text)
    spans = []  # (img, s, t, lb, col, 行序, OCR 文字)
    for k, (img, pr) in enumerate(zip(imgs, ocr)):
        _, lb = clusters(pr)
        if len(lb) < MIN_LEN:
            continue
        d, s, t = semi_global(pb, lb)
        if d / len(lb) > MAX_NED:
            continue
        s, t = snap(pb, s, t, lb)
        spans.append([img, s, t, lb, cols[k] if cols else 0, k, pr])
    drop = set()
    for i in range(len(spans) - 1):
        a, b = spans[i], spans[i + 1]
        gap = pb[a[2]:b[1]]
        # 只看真正相鄰的兩行：中間有行沒對上時，缺口是那一行的字
        if a[4] != b[4] or b[5] != a[5] + 1 or b[1] <= a[2] or not gap.strip() or GAP in gap or len(gap.strip()) > MAX_GAP:
            continue
        drop |= {a[0], b[0]}
        if events is not None:
            events.append({"page": page, "a": Path(a[0]).stem, "b": Path(b[0]).stem, "gap": gap})
    labels = []
    for img, s, t, lb, _, _, pr in spans:
        if img in drop:
            continue
        span = pb[s:t]
        if GAP in span or (s > 0 and pb[s - 1] == GAP) or (t < len(pb) and pb[t] == GAP):
            continue  # 貼著缺文邊界的行，標籤可能不完整
        label = printed_capitals(nfc("".join(cl[s:t])).strip(), pr)
        lbase = base(label)
        if abs(len(lbase) - len(lb)) > max(3, 0.25 * len(lb)):
            continue  # 長度差太多：行圖含有標籤外的文字，或切割有誤
        labels.append({"img": str(img), "page": page, "book": eng, "text": label,
                       "ocr": pr, "ned": round(lev(lbase, lb) / len(lb), 3)})
    if drop:
        print(f"  {page}: {len(drop)} 行與鄰行之間有缺字，不收")
    return labels


def clean_manual(auto):
    """把前次人工標註分類：ok / ok-text（無自動標籤但與經文相符）/ offbyone / bad。"""
    if not MANUAL.exists():
        return []
    ml = json.load(open(MANUAL, encoding="utf-8"))
    by_img = {a["img"]: a["text"] for a in auto}
    pm, pages = load_page_map()
    filled = load_rom_verses()
    texts = {}
    out = []
    for m in ml:
        img = str(LINE_IMAGES / m["filename"])
        page, idx = re.match(r"(\d+)/\d+_line_(\d+)\.png", m["filename"]).groups()
        idx = int(idx)
        gt = nfc(m["ground_truth"]).strip()
        gb = base(gt)
        own = by_img.get(img)
        status = "bad"
        if own is not None:
            status = "ok" if lev(base(own), gb) / max(len(gb), 1) <= 0.15 else "bad"
        if status == "bad":
            for k in (idx - 1, idx + 1):
                nb = by_img.get(str(LINE_IMAGES / page / f"{page}_line_{k:04d}.png"))
                if nb and lev(base(nb), gb) / max(len(gb), 1) <= 0.1:
                    status = "offbyone"
        if status == "bad" and own is None and len(gb) >= MIN_LEN:
            if page not in texts:
                texts[page] = clusters(page_text_for(pm, pages, page, filled)[2])[1]
            d, _, _ = semi_global(texts[page], gb)
            if d / len(gb) <= 0.1:
                status = "ok-text"
        out.append({"img": img, "page": page, "idx": idx, "text": gt, "status": status})
    return out


def make_page_crops(targets, pm, pages, filled, from_recognized=False):
    """用整頁圖依合併後的行框裁切（與 recognize.py 相同的裁法），產生標籤與對應的測試集。

    輸出 WORK/pagecrops/<page>/<page>_<k>.png、labels/auto_labels_pages.json、labels/manual_pages.json。
    """
    from PIL import Image
    from common import PUBLIC, erase_rule, page_lines, tight_crop
    manual = {}
    if MANUAL.exists():
        for m in json.load(open(MANUAL, encoding="utf-8")):
            page, idx = re.match(r"(\d+)/\d+_line_(\d+)\.png", m["filename"]).groups()
            manual[(page, int(idx))] = nfc(m["ground_truth"]).strip()
    all_imgs, by_page, by_page_cols, manual_pages = [], {}, {}, []
    for p, eng, text in targets:
        im = Image.open(PUBLIC / "images" / f"{p}.webp").convert("L")
        boxes, rx = page_lines(p, im)
        by_page_cols[p] = [b["col"] for b in boxes]
        im = erase_rule(im, rx)
        d = WORK / "pagecrops" / p
        if d.exists():
            for old in d.glob("*.png"):
                old.unlink()  # 行框的編號會隨 page_lines 的改動位移，一律重裁，不能沿用舊圖
        d.mkdir(parents=True, exist_ok=True)
        paths = []
        for k, b in enumerate(boxes):
            out = d / f"{p}_{k:03d}.png"
            tight_crop(im, b["x0"], b["y0"] - 8, b["x1"], b["y1"] + 8).save(out)
            paths.append(str(out))
            if len(b["idx"]) == 1 and (p, b["idx"][0]) in manual:
                manual_pages.append({"img": str(out), "page": p, "text": manual[(p, b["idx"][0])]})
        by_page[p] = paths
        all_imgs.extend(paths)
    print(f"page crops: {len(all_imgs)}; manual-labelled crops: {len(manual_pages)}")
    if from_recognized:
        # 用自己訓練好的模型的辨識結果（recognize.py 的輸出）當對齊依據，比 PaddleOCR 準，能對上更多行
        ocr = {}
        for p, _, _ in targets:
            f = WORK / "recognized" / f"{p}.json"
            if not f.exists():
                print(f"  {p}: 沒有辨識結果，略過（請先 recognize.py --pages {p}）")
                continue
            lines = json.load(open(f, encoding="utf-8"))["lines"]
            if len(lines) != len(by_page[p]):
                # 行框由 page_lines 決定；辨識結果若是舊版裁法產生的，行數對不上就不能逐行對應
                print(f"  {p}: 辨識結果 {len(lines)} 行、目前裁法 {len(by_page[p])} 行，不一致，略過")
                continue
            for path, ln in zip(by_page[p], lines):
                ocr[path] = ln["text"]
        out_name = "auto_labels_pages_recognized.json"
    else:
        ocr = dict(zip(all_imgs, ocr_lines(all_imgs)))
        out_name = "auto_labels_pages.json"
    auto, events = [], []
    for p, eng, text in targets:
        auto.extend(align_page(p, eng, text, by_page[p], [ocr.get(i, "") for i in by_page[p]], by_page_cols[p], events))
    json.dump(events, open(WORK / "labels" / "gap_events.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(f"相鄰兩行之間有缺字：{len(events)} 處，{2 * len(events)} 行以內不收（labels/gap_events.json）")
    json.dump(auto, open(WORK / "labels" / out_name, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    json.dump(manual_pages, open(WORK / "labels" / "manual_pages.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(f"auto labels (page crops): {len(auto)}")


def main():
    import sys as _sys
    pm, pages = load_page_map()
    filled = load_rom_verses()  # 不含 OCR 草稿：草稿頁的標籤會是模型自己的輸出
    errata = load_errata()  # 標籤要照原書印法，正本改成規範寫法的地方換回去，模型才不會學到「補調符」
    for eng, verses in filled.items():
        for key in verses:
            verses[key] = as_printed(eng, key, verses[key], errata)
            if key[1] == 1 and eng != "Psalms":  # 章首第一個音節印成放大字母＋小型大寫，標籤照印寫全大寫（詩篇的第 1 節是題目）
                verses[key] = smallcap_first(verses[key])
    targets = []
    for p in pages:
        eng, vs, text = page_text_for(pm, pages, p, filled)
        if vs and any(x in filled.get(eng, {}) for x in vs):
            targets.append((p, eng, text))
    print(f"pages with ground truth: {len(targets)}")
    (WORK / "labels").mkdir(parents=True, exist_ok=True)
    if "--page-crops" in _sys.argv:
        make_page_crops(targets, pm, pages, filled, from_recognized="--from-recognized" in _sys.argv)
        return
    all_imgs = []
    for p, _, _ in targets:
        all_imgs.extend(sorted(glob.glob(str(LINE_IMAGES / p / "*.png"))))
    print(f"line images to OCR: {len(all_imgs)}")
    ocr = dict(zip(all_imgs, ocr_lines(all_imgs)))
    auto = []
    for p, eng, text in targets:
        imgs = sorted(glob.glob(str(LINE_IMAGES / p / "*.png")))
        auto.extend(align_page(p, eng, text, imgs, [ocr[i] for i in imgs]))
    (WORK / "labels").mkdir(parents=True, exist_ok=True)
    json.dump(auto, open(WORK / "labels" / "auto_labels.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(f"auto labels: {len(auto)}")
    manual = clean_manual(auto)
    json.dump(manual, open(WORK / "labels" / "manual_clean.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    from collections import Counter
    print("manual labels by status:", Counter(m["status"] for m in manual))


if __name__ == "__main__":
    main()
