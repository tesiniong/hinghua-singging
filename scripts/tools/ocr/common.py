#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OCR 工具共用模組：路徑、平話字文字處理、對齊演算法、頁面與經節對應。

行圖與模型都放在 repo 外，位置可用環境變數覆寫：
  HINGHUA_OCR_LINES  行圖目錄（<page>/<page>_line_NNNN.png）
  HINGHUA_OCR_SEG    kraken 版面切割 JSON（<page>.json，與行圖同序）
  HINGHUA_OCR_WORK   工作目錄（標籤、資料集、模型、辨識結果）
"""

import json
import os
import re
import sys
import unicodedata
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _paths import DATA, PUBLIC  # noqa: E402
import book_info as B  # noqa: E402

LINE_IMAGES = Path(os.environ.get("HINGHUA_OCR_LINES", "/home/siniong/projects/buc_ocr/output/line_images"))
SEG_JSON = Path(os.environ.get("HINGHUA_OCR_SEG", "/home/siniong/projects/buc_ocr/output/json_results"))
WORK = Path(os.environ.get("HINGHUA_OCR_WORK", "/home/siniong/projects/hinghua-ocr-work"))

BOOKS = {b["eng"]: b for b in B.OLD_TESTAMENT_BOOKS + B.NEW_TESTAMENT_BOOKS}
ROM_TO_ENG = {unicodedata.normalize("NFC", b["rom"]): b["eng"] for b in BOOKS.values()}
GAP = "§"  # 頁面文字中「此處經文尚未錄入」的哨兵
DRAFT_FILE = DATA / "ocr-draft.json"  # OCR 填入、尚未校對的節（見 docs/ocr.md「辨識草稿」）
ERRATA_FILE = DATA / "print-errata.tsv"  # 原書印錯、正本照規範寫的地方（見 docs/ocr.md「印刷勘誤」）


# ---------- 文字 ----------

def nfd(s):
    return unicodedata.normalize("NFD", s)


def nfc(s):
    return unicodedata.normalize("NFC", s)


def clusters(text):
    """把 NFD 文字切成「基底字元 + 後續組合符號」叢集。

    回傳 (叢集列表, 去符號字串)。去符號字串裡 ⁿ 視為 n，供對齊與比對用。
    """
    out = []
    for ch in nfd(text):
        if unicodedata.combining(ch) and out:
            out[-1] += ch
        else:
            out.append(ch)
    base_str = "".join("n" if c[0] == "ⁿ" else c[0] for c in out)
    return out, base_str


def base(text):
    return clusters(text)[1]


_CAP_MOVED = re.compile("([AEOU])(̤?)([aeiou])(̤?)([́̂̄̍])(.*)$", re.S)
_CAP_NORMAL = re.compile("([AEOU])(̤?)([́̂̄̍])([aeiou])(.*)$", re.S)
_CAP_ON_N = re.compile("([AEIOU])(̤?)n([́̂̄̍])(.*)$", re.S)  # O̤ńg、In̍g、An̍g、E̤ńg、Ṳn̂g
_CAP_NORMAL_N = re.compile("([AEIOU])(̤?)([́̂̄̍])n(.*)$", re.S)


def capital_tone_normal(syl):
    """原書在大寫母音後面的字母上印調符的兩種情形，回傳把調符移回大寫字母的寫法，不是這種形狀回傳 None：

    1. 大寫母音開頭的雙母音，調符印在後面的小寫母音上（Ai̍、Aū、A̤ú；A̍i 約四分之一這樣印，不是固定規則）→ A̍i、Āu、Á̤u。
    2. 大寫母音後接 n，調符印在 n 上（O̤ńg、In̍g、An̍g、E̤ńg、Ṳn̂g；同一頁也有印在母音上的）→ Ó̤ng、I̍ng。
       章首放大字母後的小型大寫（O̤ŃG）也是這樣印，先用 smallcap_normal 轉成 O̤ńg 再移。
    呼叫端要自己確認原寫法不合法、移回後合法（Uá 本來就合法，不能改成 Úa；n̄g 本來就合法）。"""
    m = _CAP_MOVED.match(nfd(syl))
    if m:
        cap, below, vowel, below2, tone, rest = m.groups()
        return nfc(cap + below + tone + vowel + below2 + rest)
    m = _CAP_ON_N.match(nfd(syl))
    if m:
        cap, below, tone, rest = m.groups()
        return nfc(cap + below + tone + "n" + rest)
    return None


def capital_tone_printed(syl):
    """capital_tone_normal 的反向：A̍i → Ai̍、Ó̤ng → O̤ńg。"""
    m = _CAP_NORMAL.match(nfd(syl))
    if m:
        cap, below, tone, vowel, rest = m.groups()
        return nfc(cap + below + vowel + tone + rest)
    m = _CAP_NORMAL_N.match(nfd(syl))
    if m:
        cap, below, tone, rest = m.groups()
        return nfc(cap + below + "n" + tone + rest)
    return None


def _letter_runs(text):
    """NFD 文字切成 (是否為音節, 片段)：音節＝連續的字母與附加符號。"""
    out, cur, is_syl = [], "", None
    for ch in nfd(text):
        s = ch.isalpha() or (unicodedata.combining(ch) and is_syl)
        if is_syl is None or s != is_syl:
            if cur:
                out.append((is_syl, cur))
            cur, is_syl = ch, s
        else:
            cur += ch
    if cur:
        out.append((is_syl, cur))
    return out


def smallcap_first(text):
    """章首第一個音節原書印成放大字母＋小型大寫（IO̤H-seh、NN̄G gá̤、O̤ŃG）：訓練標籤照印，把它寫成全大寫。"""
    runs = _letter_runs(text)
    for k, (syl, s) in enumerate(runs):
        if syl:
            runs[k] = (syl, s.upper())
            break
    return nfc("".join(s for _, s in runs))


def smallcap_normal_first(text):
    """只把第一個音節（章首放大字母＋小型大寫）從全大寫改回首字母大寫。經文中也有整句全大寫的刻字
    （出埃及記 28:36、39:30 的 SIÁⁿ-SI̍NG HŌ̤NG-SEŌ Á̤-HÓ̤-HUA），那些照印，所以呼叫端只對每章第 1 節用。"""
    runs = _letter_runs(text)
    for k, (syl, s) in enumerate(runs):
        if syl:
            letters = [c for c in s if c.isalpha() and c != "ⁿ"]
            if len(letters) >= 2 and all(c.isupper() for c in letters):
                runs[k] = (syl, s[0] + s[1:].lower())
            break
    return nfc("".join(s for _, s in runs))


def smallcap_normal(text):
    """smallcap_first 的反向（填草稿、比對正本時用）：兩個字母以上、全部大寫的音節改成只有首字母大寫（IO̤H → Io̤h）。
    ⁿ 不算（沒有大寫）。頁眉與經文中的全大寫刻字也會被改，填草稿與比對正本要用 smallcap_normal_first。"""
    out = []
    for syl, s in _letter_runs(text):
        letters = [c for c in s if c.isalpha() and c != "ⁿ"]
        if syl and len(letters) >= 2 and all(c.isupper() for c in letters):
            s = s[0] + s[1:].lower()
        out.append(s)
    return nfc("".join(out))


def lev(a, b):
    """一般 Levenshtein 距離（短字串用）。"""
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(pairs):
    """[(pred, gt)] → (含符號 CER, 去符號 CER)。"""
    e = tot = eb = totb = 0
    for pred, gt in pairs:
        e += lev(nfd(pred or ""), nfd(gt))
        tot += len(nfd(gt))
        eb += lev(base(pred or ""), base(gt))
        totb += len(base(gt))
    return e / max(tot, 1), eb / max(totb, 1)


# ---------- 對齊 ----------

def _sg_end(hay, needle, anchored=False):
    """needle 對 hay 任一子字串的最小編輯距離（向量化 DP）。

    anchored=True 時子字串必須從 hay 開頭開始。回傳 (距離, 子字串結尾索引)。
    """
    H = np.frombuffer(hay.encode("utf-32-le"), dtype=np.uint32)
    n = len(H)
    idx = np.arange(n + 1)
    prev = idx.astype(np.int32).copy() if anchored else np.zeros(n + 1, dtype=np.int32)
    for ch in needle:
        sub = prev[:-1] + (H != ord(ch))
        dele = prev[1:] + 1
        full = np.concatenate(([prev[0] + 1], np.minimum(sub, dele)))
        prev = np.minimum.accumulate(full - idx) + idx  # 插入：cur[j] = min(cur[j-1]+1, …)
    t = int(np.argmin(prev))
    return int(prev[t]), t


def semi_global(hay, needle):
    """回傳 (距離, 起點, 終點)：needle 與 hay[起點:終點] 的編輯距離最小。"""
    d, t = _sg_end(hay, needle)
    _, t2 = _sg_end(hay[:t][::-1], needle[::-1], anchored=True)
    return d, t - t2, t


def snap(page_base, s, t, line_base, window=3):
    """把對齊區間吸附到詞界（空格或連字號）；行尾若斷在連字號前則把連字號納入。"""
    n = len(page_base)

    def is_start(k):
        return k == 0 or page_base[k - 1] in " -" + GAP

    def is_end(k):
        return k == n or page_base[k] in " -" + GAP or page_base[k - 1] == "-"

    starts = [k for k in range(max(0, s - window), min(n, s + window) + 1) if is_start(k)] or [s]
    ends = [k for k in range(max(0, t - window), min(n, t + window) + 1) if is_end(k)] or [t]
    best = None
    for a in starts:
        for b in ends:
            if b <= a:
                continue
            key = (lev(page_base[a:b], line_base), abs(a - s) + abs(b - t))
            if best is None or key < best[0]:
                best = (key, a, b)
    if best is None:
        return s, t
    _, a, b = best
    if b < n and page_base[b] == "-":
        b += 1
    return a, b


# ---------- 頁面與經節 ----------

def load_page_map():
    pm = json.load(open(DATA / "page-ocr-results.json", encoding="utf-8"))
    return pm, sorted(pm)


def load_draft():
    """ocr-draft.json → {英文書名: {(章, 節): [校對旗標, …]}}。檔案不存在時回傳空字典。"""
    if not DRAFT_FILE.exists():
        return {}
    raw = json.load(open(DRAFT_FILE, encoding="utf-8"))
    return {eng: {tuple(int(x) for x in k.split(":")): flags for k, flags in verses.items()}
            for eng, verses in raw.items()}


def save_draft(draft):
    """寫回 ocr-draft.json：書卷依聖經順序、節依章節排序、一節一行，輸出才可重現且 diff 好讀。"""
    order = {e: i for i, e in enumerate(BOOKS)}
    out = ["{"]
    books = [e for e in sorted(draft, key=lambda e: order.get(e, 10**6)) if draft[e]]
    for bi, eng in enumerate(books):
        out.append(f" {json.dumps(eng)}: {{")
        keys = sorted(draft[eng])
        for ki, (c, v) in enumerate(keys):
            flags = json.dumps(list(draft[eng][(c, v)]), ensure_ascii=False)
            out.append(f'  "{c}:{v}": {flags}' + ("," if ki < len(keys) - 1 else ""))
        out.append(" }" + ("," if bi < len(books) - 1 else ""))
    out.append("}")
    DRAFT_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")


def load_errata():
    """print-errata.tsv → [(英文書名或 "*", (章, 節) 或 None, 印刷寫法, 規範寫法)]。"""
    if not ERRATA_FILE.exists():
        return []
    out = []
    for line in open(ERRATA_FILE, encoding="utf-8"):
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.rstrip("\n").split("\t")
        if len(cols) < 4:
            continue
        eng, ref, printed, normal = cols[:4]
        key = None if ref.strip() == "*" else tuple(int(x) for x in ref.split(":"))
        out.append((eng.strip(), key, nfc(printed.strip()), nfc(normal.strip())))
    return out


def as_printed(eng, key, text, errata):
    """把規範寫法換回原書的印法（做訓練標籤與校對比對時，要跟圖上印的一致）。"""
    for e, k, printed, normal in errata:
        if (e == "*" or e == eng) and (k is None or k == key) and normal in nfc(text):
            text = nfc(text).replace(normal, printed)
    return text


def load_rom_verses(path=None, exclude_draft=True):
    """rom.txt → {英文書名: {(章, 節): 經文}}，只收有內容的節。

    預設不含 OCR 草稿的節（ocr-draft.json）：草稿是模型自己的輸出，
    當訓練標籤或音節詞表會把辨識錯誤學回去。要連草稿一起讀時傳 exclude_draft=False。
    """
    filled = {}
    book = ch = None
    key = None
    for line in open(path or DATA / "rom.txt", encoding="utf-8"):
        if line.startswith("# "):
            book = ROM_TO_ENG.get(nfc(line[2:].strip()))
            key = None
        elif line.startswith("## "):
            ch = int(line[3:])
            key = None
        elif line.startswith("###") or not line.strip():
            key = None
        else:
            m = re.match(r"^(\d+)\s*(.*)", line)
            if m and book:
                key = (ch, int(m.group(1)))
                if m.group(2).strip():
                    filled.setdefault(book, {})[key] = m.group(2).strip()
                else:
                    key = None
            elif key and book:  # 詩歌體的續行
                filled[book][key] += " " + line.strip()
    if exclude_draft:
        for eng, verses in load_draft().items():
            for key in verses:
                filled.get(eng, {}).pop(key, None)
    return filled


def verses_on_page(pm, pages, p):
    """回傳 (英文書名, [(章, 節), …])：該頁自起始經節到下一頁起始經節之前。"""
    i = pages.index(p)
    e = pm[p]["book_english"]
    if e not in BOOKS:
        return e, []
    nxt = pm[pages[i + 1]] if i + 1 < len(pages) else None
    end = (nxt["chapter"], nxt["verse"]) if nxt and nxt["book_english"] == e else (10**6, 1)
    vpc = BOOKS[e]["verses_per_chapter"]
    out = []
    c, v = pm[p]["chapter"], pm[p]["verse"]
    while (c, v) < end and c <= len(vpc):
        out.append((c, v))
        v += 1
        if v > vpc[c - 1]:
            c, v = c + 1, 1
    return e, out


def page_numbers(pm, pages, p, margin=3):
    """該頁上可能印出的數字：頁面範圍內的節號（前後各放寬 margin 節，頁面對應表偶有誤差）與章號。
    解碼時用來把上標數字往這些值偏（見 decode.rescore_numbers）；頁眉頁碼不在內。"""
    eng, vs = verses_on_page(pm, pages, p)
    if not vs:
        return set()
    vpc = BOOKS[eng]["verses_per_chapter"]
    ext = list(vs)
    k = prev_verse(eng, *vs[0])
    for _ in range(margin):
        if not k:
            break
        ext.append(k)
        k = prev_verse(eng, *k)
    c, v = vs[-1]
    for _ in range(margin):
        v += 1
        if v > vpc[c - 1]:
            c, v = c + 1, 1
            if c > len(vpc):
                break
        ext.append((c, v))
    return {v for _, v in ext} | {c for c, _ in ext}


def prev_verse(eng, c, v):
    """(章, 節) 的前一節；第一章第一節回傳 None。"""
    if v > 1:
        return (c, v - 1)
    if c > 1:
        return (c - 1, BOOKS[eng]["verses_per_chapter"][c - 2])
    return None


def page_text_for(pm, pages, p, filled):
    """整頁文字。頁面對應表記的是該頁第一個「節號」，頁首通常還有前一節的尾巴，故把前一節一併納入。"""
    eng, vs = verses_on_page(pm, pages, p)
    if not vs:
        return eng, vs, ""
    pv = prev_verse(eng, *vs[0])
    full = ([pv] if pv else []) + vs
    return eng, vs, page_text(eng, full, filled)


def chapter_heading(c):
    return f"Dā̤ {c} Ca̤uⁿ."


def page_text(eng, verses, filled):
    """依印刷慣例組出整頁文字：章標題、節號（第 1 節不印），缺文處放哨兵。"""
    parts = []
    for c, v in verses:
        if v == 1:
            parts.append(chapter_heading(c))
        text = filled.get(eng, {}).get((c, v))
        if text is None:
            if parts and parts[-1] != GAP:
                parts.append(GAP)
            continue
        parts.append(text if v == 1 else f"{v} {text}")
    return " ".join(parts)


def line_order(page):
    """讀 kraken 切割 JSON，回傳行索引依「欄、由上到下」排序後的列表，以及每行的欄與 y。"""
    d = json.load(open(SEG_JSON / f"{page}.json", encoding="utf-8"))
    info = []
    xs = []
    for i, ln in enumerate(d["lines"]):
        pts = ln["boundary"] or ln["baseline"]
        x0, x1 = min(x for x, _ in pts), max(x for x, _ in pts)
        y = sum(y for _, y in ln["baseline"]) / len(ln["baseline"])
        info.append([i, (x0 + x1) / 2, y, x1 - x0])
        xs.append((x0 + x1) / 2)
    mid = (min(xs) + max(xs)) / 2 if xs else 0
    for row in info:
        row.append(0 if row[1] < mid else 1)
    info.sort(key=lambda r: (r[4], r[2]))
    return [{"idx": r[0], "col": r[4], "y": r[2], "xmid": r[1], "width": r[3]} for r in info]


# ---------- 整頁的行框 ----------

RULE_MARGIN = 2  # 行框與欄線保持的距離（像素）；文字可能貼著欄線，欄線本身另外塗白


def long_vertical_ink(arr, x0, x1, bridge=8, dilate=2, min_run=150):
    """各直欄裡屬於「長垂直黑段」的黑點數：先水平膨脹 dilate px、垂直補起 ≤ bridge 列的小縫，
    再只計長度 ≥ min_run 的黑段。欄線再斜、再斷續都會變成長段；文字筆畫最長不過一百多列。"""
    sub = arr[:, x0:x1]
    d = sub.copy()
    for k in range(1, dilate + 1):
        d[:, k:] |= sub[:, :-k]
        d[:, :-k] |= sub[:, k:]
    run = np.zeros(d.shape[1], dtype=np.int32)
    gap = np.zeros(d.shape[1], dtype=np.int32)
    out = np.zeros(d.shape[1], dtype=np.int32)
    for row in d:
        gap = np.where(row, 0, gap + 1)
        run = np.where(row, run + 1, np.where(gap <= bridge, run, 0))
        out += (run >= min_run) & row
    return out


def thin_rule_profile(arr, lo, hi, gap0=4, gap1=12, smooth=9):
    """淡虛線欄線的特徵：每個直欄數「左右各 gap0–gap1 px 都是白的黑點」，再平滑。
    虛線整頁都在同一個 x，文字的細筆畫散在各處（見 docs/ocr.md「欄線偵測」）。"""
    h = arr.shape[0]
    a = arr[int(h * 0.1):int(h * 0.9), lo - gap1:hi + gap1]
    left = np.zeros_like(a); right = np.zeros_like(a)
    for d in range(gap0, gap1 + 1):
        left[:, d:] |= a[:, :-d]
        right[:, :-d] |= a[:, d:]
    cnt = (a & ~left & ~right).sum(axis=0)[gap1:gap1 + (hi - lo)].astype(np.float64)
    return np.convolve(cnt, np.ones(smooth), mode="same")


def column_rule(im, text_run=25, max_rule=20):
    """找出雙欄之間欄線的 x。

    先用二維特徵：頁面中段各直欄的「長垂直黑段」墨量（long_vertical_ink），實線欄線再斜、再斷續
    都是整頁最長的垂直結構，取最大值附近直欄的中心。只有淡虛線欄線的頁面沒有長段，改看細黑點
    （thin_rule_profile）：最高峰 ≥ 800、是次高峰兩倍以上、且與一維輪廓的結果差 8 px 以上才採用
    （0684、0698、0699、0716 等 10 頁；差 8 px 以內的沿用一維結果，免得行框無謂變動）。一維輪廓：
    1. 對各直欄的黑點數做移動平均（41 px），最小值是欄溝中心。
    2. 用 15 px 平滑的輪廓找兩側的「密集文字塊」（連續 text_run 直欄以上都達文字水準一半），
       取其內緣 e0、e1。
    3. 欄線通常是 e0–e1 之間墨最多的直欄；欄線若緊貼文字塊（中間只有幾像素白隙），會被算進文字塊，
       所以再看文字塊起頭 24 px 內有沒有「寬 ≤ max_rule、之後接白隙」的深色段，有就以它為準。
    不能只看整頁墨量：齊行排版的文字邊緣很黑。都找不到就回傳欄溝中心。
    """
    arr = np.asarray(im.convert("L")) < 128
    h, w = arr.shape
    lo, hi = int(w * 0.3), int(w * 0.7)
    lv = long_vertical_ink(arr, lo, hi)
    if lv.max() >= 300:
        x = int(np.argmax(lv))
        near = np.arange(max(0, x - 12), min(len(lv), x + 13))
        near = near[lv[near] >= 0.3 * lv[x]]
        return lo + int(round(near.mean()))
    old = _profile_rule(arr, lo, hi, text_run, max_rule)
    thin = thin_rule_profile(arr, lo, hi)
    x = int(np.argmax(thin))
    second = thin[np.abs(np.arange(len(thin)) - x) > 40].max()
    if thin[x] >= 800 and thin[x] >= 2 * second and abs(lo + x - old) > 8:
        return lo + x
    return _snap_to_gutter(arr, old)


def _snap_to_gutter(arr, x, span=120, min_white=30):
    """一維輪廓的結果若只有一側是白隙（落在文字塊邊緣，另一側才是欄溝），改取附近最寬白帶的中心。

    沒有可見欄線的頁（0016、0021、0023 等 6 頁）一維輪廓會停在左欄文字右緣，左欄行尾被裁；
    真的欄線兩側都有白隙，不動。白帶：15 px 平滑的直欄墨量 < 文字水準 15%、寬 ≥ min_white。"""
    h, w = arr.shape
    prof = arr[int(h * 0.1):int(h * 0.9)].sum(axis=0).astype(np.float64)
    level = np.percentile(prof[int(w * 0.3):int(w * 0.7)], 70)
    w5 = np.convolve(prof, np.ones(5) / 5, mode="same") < 0.1 * level
    lw, rw = w5[x - 25:x - 8].mean(), w5[x + 8:x + 25].mean()
    if not ((lw < 0.2 and rw >= 0.6) or (rw < 0.2 and lw >= 0.6)):
        return x
    white = np.convolve(prof, np.ones(15) / 15, mode="same") < 0.15 * level
    best, i = None, x - span
    while i < x + span:
        if white[i]:
            j = i
            while j < x + span and white[j]:
                j += 1
            if j - i >= min_white and (best is None or j - i > best[1] - best[0]):
                best = (i, j)
            i = j
        else:
            i += 1
    if best is None or abs((best[0] + best[1]) // 2 - x) < 8:
        return x
    return (best[0] + best[1]) // 2


def _profile_rule(arr, lo, hi, text_run, max_rule):
    """column_rule 的一維輪廓退回法（說明見 column_rule）。"""
    h, w = arr.shape
    ink = arr[int(h * 0.1):int(h * 0.9)].sum(axis=0).astype(np.float64)
    s41 = np.convolve(ink, np.ones(41) / 41, mode="same")
    gutter = lo + int(np.argmin(s41[lo:hi]))
    level = np.percentile(ink[lo:hi], 70)
    dense = np.convolve(ink, np.ones(15) / 15, mode="same") > 0.5 * level

    def block_edge(step):
        """從欄溝中心往 step 方向走，回傳第一個密集文字塊靠欄溝那一側的邊緣（含）。"""
        x, run = gutter, 0
        while 0 <= x < w:
            run = run + 1 if dense[x] else 0
            if run >= text_run:
                return x - step * (text_run - 1)
            x += step
        return gutter - step * 200
    e0, e1 = block_edge(-1), block_edge(1)
    cands = []
    if e1 - e0 > 8:
        x = e0 + 4 + int(np.argmax(ink[e0 + 4:e1 - 3]))
        cands.append((ink[x], x))
    # 緊貼文字塊的欄線：文字塊起頭的窄深色段，後面（往文字方向）接著白隙
    for edge, step in ((e1, 1), (e0, -1)):
        x = edge
        while 0 <= x < w and ink[x] < 0.3 * level and abs(x - edge) < 6:
            x += step  # 跳過邊緣的淡欄
        a = x
        while 0 <= x < w and ink[x] >= 0.3 * level and abs(x - a) <= max_rule:
            x += step
        b = x - step
        if 0 < abs(b - a) + 1 <= max_rule and 0 <= x + step < w and ink[x] < 0.1 * level and ink[x + step] < 0.1 * level:
            seg = ink[min(a, b):max(a, b) + 1]
            cands.append((seg.sum() / len(seg), (a + b) // 2))
    if not cands:
        return gutter
    return max(cands)[1]


def text_bound(im, x_from, direction, med_h, max_extend):
    """從 x_from 往 direction（+1 右／-1 左）找欄的外緣：最多外放 max_extend，碰到頁緣或裝訂陰影（整欄墨量很大）就停。"""
    arr = np.asarray(im.convert("L")) < 128
    h = arr.shape[0]
    band = arr[int(h * 0.1):int(h * 0.9)]
    x = int(x_from)
    for _ in range(int(max_extend)):
        nx = x + direction
        if nx < 0 or nx >= arr.shape[1] or band[:, nx].sum() > 0.3 * band.shape[0]:
            break
        x = nx
    return x


def erase_rule(im, rx, band=150, tilt=12):
    """把欄線塗白。欄線可能略斜、粗細不一或斷續，故分段偵測：每段在欄線 x ±tilt 內找墨量超過
    段高三成的直欄，把這些直欄連同左右各 3 px 塗白。搜尋範圍要小：貼著欄線的行尾短詞比欄線還黑，
    範圍一大就會被當成欄線塗掉。"""
    arr = np.array(im.convert("L"))
    h, w = arr.shape
    lo, hi = max(0, rx - tilt), min(w, rx + tilt + 1)
    for y0 in range(0, h, band):
        seg = arr[y0:y0 + band, lo:hi] < 128
        ink = seg.sum(axis=0)
        thresh = 0.3 * seg.shape[0]
        peak = int(np.argmax(ink))
        if ink[peak] <= thresh:
            continue
        # 只塗與峰值相連的深色直欄：齊頭排版讓每行首字母的筆畫也落在同一直欄，但它與欄線之間有白隙
        a, b = peak, peak
        while a > 0 and ink[a - 1] > thresh:
            a -= 1
        while b < len(ink) - 1 and ink[b + 1] > thresh:
            b += 1
        arr[y0:y0 + band, max(0, lo + a - 3):lo + b + 4] = 255
    return Image.fromarray(arr)


def tight_crop(im, x0, y0, x1, y1, margin=12, min_ink=3):
    """在框內找墨跡的左右範圍，貼著墨跡裁切（訓練用的行圖就是這樣切的）。"""
    x0, y0, x1, y1 = int(x0), int(max(0, y0)), int(min(im.width, x1)), int(min(im.height, y1))
    arr = np.asarray(im.crop((x0, y0, x1, y1))) < 128
    cols = np.where(arr.sum(axis=0) >= min_ink)[0]
    if len(cols) == 0:
        return im.crop((x0, y0, x1, y1))
    left = max(x0, x0 + int(cols[0]) - margin)
    right = min(x1, x0 + int(cols[-1]) + margin + 1)
    return im.crop((left, y0, right, y1))


def fill_line_gaps(boxes, im, med_h, gap_ratio=1.7, min_ink_ratio=0.004):
    """前次切割偶爾漏掉整行（少數頁一連漏十幾行，整節經文就不見了）。

    每欄相鄰兩行的距離若超過行距的 gap_ratio 倍，就在缺口裡對該欄做墨跡的水平投影，
    有墨的連續列段當成一行補回去（synth=True）。缺口裡沒有墨（章與章之間的空白）就不補。
    """
    arr = np.asarray(im.convert("L")) < 128
    out = list(boxes)
    for col in (0, 1):
        rows = sorted((b for b in boxes if b["col"] == col and not b["dropcap"]), key=lambda b: b["y"])
        if len(rows) < 5:
            continue
        gaps_all = sorted(rows[i + 1]["y"] - rows[i]["y"] for i in range(len(rows) - 1))
        pitch = gaps_all[len(gaps_all) // 2]
        x0 = int(min(b["x0"] for b in rows))
        x1 = int(max(b["x1"] for b in rows))
        # 用同欄既有的行估計：基線到墨跡底部的距離（下伸部）、一行墨跡的高度
        thresh = max(5, min_ink_ratio * (x1 - x0))
        descs, ink_hs = [], []
        for b in rows:
            seg = arr[int(max(0, b["y0"])):int(b["y1"]), x0:x1]
            ink = np.where(seg.sum(axis=1) >= thresh)[0]
            if len(ink):
                descs.append(int(max(0, b["y0"])) + int(ink[-1]) - b["y"])
                ink_hs.append(int(ink[-1] - ink[0]))
        desc = sorted(descs)[len(descs) // 2] if descs else 0.25 * med_h
        ink_h = sorted(ink_hs)[len(ink_hs) // 2] if ink_hs else 0.7 * pitch
        for i in range(len(rows) - 1):
            ya, yb = rows[i]["y"], rows[i + 1]["y"]
            if yb - ya <= gap_ratio * pitch:
                continue
            n_exp = round((yb - ya) / pitch) - 1  # 依行距，缺口裡應有幾行
            # 缺口範圍：避開上下兩行自己的墨跡
            top, bottom = int(ya + 0.45 * pitch), int(yb - 0.75 * pitch)
            if bottom - top < 0.4 * pitch:
                continue
            counts = arr[top:bottom, x0:x1].sum(axis=1)
            prof = counts >= thresh
            runs, start, blank = [], None, 0
            for k, on in enumerate(prof):
                if on:
                    if start is None:
                        start = k
                    blank = 0
                elif start is not None:
                    blank += 1
                    if blank > 8:  # 字母與上方符號之間的小空隙不算斷行
                        runs.append((start, k - blank))
                        start, blank = None, 0
            if start is not None:
                runs.append((start, len(prof) - 1))
            # 相鄰行之間常有下伸部與上方符號相接，投影不會斷：太高的段落依行距在墨量最少處切開。
            # 段落比單行墨跡高不到 1.4 倍時通常是一行；但段落數少於行距推算的行數時，一定有兩行黏在一起
            # （1167 缺口裡兩行讀成一行，切節後把亂碼塞進馬太 12:44）
            split = []
            for r0, r1 in runs:
                n = max(1, round((r1 - r0) / pitch))
                if n == 1 or (r1 - r0 < 1.4 * ink_h and len(runs) >= n_exp):
                    split.append((r0, r1))
                    continue
                cuts = [r0]
                for k in range(1, n):
                    want = r0 + k * (r1 - r0) / n
                    lo, hi = int(max(r0 + 1, want - 0.25 * pitch)), int(min(r1 - 1, want + 0.25 * pitch))
                    cuts.append(lo + int(np.argmin(counts[lo:hi + 1])) if hi > lo else int(want))
                cuts.append(r1)
                split.extend((cuts[k], cuts[k + 1]) for k in range(n))
            for r0, r1 in split:
                if r1 - r0 < 0.3 * med_h:
                    continue  # 雜點、殘留的欄線碎片
                y_base = top + r1 - desc
                out.append({"idx": [], "col": col, "x0": x0, "x1": x1, "y0": top + r0 - 4, "y1": top + r1 + 4,
                            "y": y_base, "dropcap": False, "synth": True})
    out.sort(key=lambda b: (b["col"], b["y"], b["x0"]))
    return out


def page_lines(page, im=None):
    """讀切割 JSON，把被欄線切碎的行框合併回整行。

    前次切割先以亮度切欄再各自切行，欄線附近的最後一個詞常被切成獨立碎片，
    也常出現只含欄線的垃圾框。這裡把框限制在欄線的同一側、丟掉太窄的框，
    再把同欄同基線的框取聯集。回傳 (依欄與 y 排序的框列表, 欄線 x)。
    每個框：idx（原始行索引列表）、col、x0、x1、y0、y1、y（基線）、dropcap、header、footer、
    synth（前次切割漏掉、由 fill_line_gaps 用墨跡投影補回的行）、shift（recenter_lines 往下移了幾 px）、
    straddle（跨在兩行之間的多餘框，見 flag_straddles）。
    """
    seg = json.load(open(SEG_JSON / f"{page}.json", encoding="utf-8"))["lines"]
    im = im or Image.open(PUBLIC / "images" / f"{page}.webp")
    rx = column_rule(im)
    boxes = []
    for i, ln in enumerate(seg):
        pts = ln["boundary"] or ln["baseline"]
        x0, x1 = min(x for x, _ in pts), max(x for x, _ in pts)
        y0, y1 = min(y for _, y in pts), max(y for _, y in pts)
        yb = sum(y for _, y in ln["baseline"]) / len(ln["baseline"])
        col = 0 if (x0 + x1) / 2 < rx else 1
        if x1 - x0 < 50:
            continue
        # 前次切欄的位置不一定貼著欄線，行框一律拉到欄線兩側，讓裁切涵蓋整行（欄線另外塗白）
        if col == 0:
            x1 = rx - RULE_MARGIN
        else:
            x0 = rx + RULE_MARGIN
        boxes.append({"idx": [i], "col": col, "x0": x0, "x1": x1, "y0": y0, "y1": y1, "y": yb, "dropcap": False})
    heights = sorted(b["y1"] - b["y0"] for b in boxes)
    med_h = heights[len(heights) // 2] if heights else 100
    kept = []
    for b in boxes:
        tall = b["y1"] - b["y0"] > 1.6 * med_h
        if tall and 0.5 * med_h <= b["x1"] - b["x0"] < 3 * med_h:
            b["dropcap"] = True  # 章首放大字母：獨立成框，排在該行之前
            b["y"] = b["y0"] + med_h * 0.5
        elif tall:
            continue  # 太高又不像放大字母：欄線碎片、館藏章之類的垃圾
        kept.append(b)
    boxes = kept
    # 切割多邊形的高度有時只涵蓋半行：以基線為準，把每個框至少撐到本頁典型的行高
    normal = [b for b in boxes if not b["dropcap"]]
    above = below = 0
    if len(normal) >= 5:
        above = sorted(b["y"] - b["y0"] for b in normal)[len(normal) // 2]
        below = sorted(b["y1"] - b["y"] for b in normal)[len(normal) // 2]
        for b in normal:
            b["y0"] = min(b["y0"], b["y"] - above)
            b["y1"] = max(b["y1"], b["y"] + below)
    # 切割多邊形常漏掉行首的上標節號與行尾的短詞：每欄的行框一律拉到該欄的左右邊界。
    # 靠欄線的一側以欄線為界；外側取整欄最寬的行再往外放一個音節寬（多邊形不一定包到行尾孤立的短詞），
    # 碰到頁緣或裝訂陰影就停；多出來的空白 tight_crop 會裁掉。
    for col in (0, 1):
        wide = [b for b in boxes if b["col"] == col and not b["dropcap"] and b["x1"] - b["x0"] > 8 * med_h]
        if len(wide) < 3:
            continue
        if col == 0:
            left = text_bound(im, min(b["x0"] for b in wide), -1, med_h, 1.2 * med_h)
            right = rx - RULE_MARGIN
        else:
            left = rx + RULE_MARGIN
            right = text_bound(im, max(b["x1"] for b in wide), 1, med_h, 1.2 * med_h)
        for b in boxes:
            if b["col"] == col and not b["dropcap"]:
                b["x0"], b["x1"] = max(0, min(b["x0"], left)), max(b["x1"], right)
    boxes.sort(key=lambda b: (b["col"], b["y"], b["x0"]))
    merged = []
    for b in boxes:
        m = merged[-1] if merged else None
        if m and not b["dropcap"] and not m["dropcap"] and m["col"] == b["col"] and abs(m["y"] - b["y"]) <= 40:
            if b["x1"] - b["x0"] > m["x1"] - m["x0"]:
                m["y"], m["y0"], m["y1"] = b["y"], b["y0"], b["y1"]  # 垂直範圍以最寬的那塊為準
            m["x0"], m["x1"] = min(m["x0"], b["x0"]), max(m["x1"], b["x1"])
            m["idx"] += b["idx"]
        else:
            merged.append(dict(b))
    merged = fill_line_gaps(merged, im, med_h)
    # 頁眉與頁碼：每欄最上／最下一行若與相鄰行的距離明顯大於行距，就是頁眉／頁碼
    for col in (0, 1):
        rows = [b for b in merged if b["col"] == col and not b["dropcap"]]
        if len(rows) < 4:
            continue
        gaps = sorted(rows[i + 1]["y"] - rows[i]["y"] for i in range(len(rows) - 1))
        pitch = gaps[len(gaps) // 2]
        if rows[1]["y"] - rows[0]["y"] > 1.6 * pitch:
            rows[0]["header"] = True
        if rows[-1]["y"] - rows[-2]["y"] > 1.3 * pitch:
            rows[-1]["footer"] = True
    for b in merged:
        b.setdefault("header", False)
        b.setdefault("footer", False)
        b.setdefault("synth", False)
        b["shift"] = 0
        if b["synth"] and len(normal) >= 5:
            b["y0"] = min(b["y0"], b["y"] - above)
            b["y1"] = max(b["y1"], b["y"] + below)
    if len(normal) >= 5:
        recenter_lines(merged, above, below)
    flag_straddles(merged)
    return merged, rx


def flag_straddles(boxes):
    """前次切割偶有一個框跨在上下兩行之間、各框進半行（多半在章首放大字母旁）：讀出來是兩行各半的亂碼，
    切節時還會被塞進經文（1216 的馬可 16:1 多出「Buah-na-ṳ̍h na-ṳ̄ng geo̍, ngang-」）。
    同欄上下兩行彼此約一個行距、本框離兩邊都約半個行距，就標 straddle；辨識時輸出空字串、不進訓練。
    不刪框：行數與行序不變（recognized/、Claude 標籤以行序為鍵）。
    """
    for b in boxes:
        b["straddle"] = False
    for col in (0, 1):
        rows = [b for b in boxes if b["col"] == col and not (b["dropcap"] or b["header"] or b["footer"])]
        if len(rows) < 6:
            continue
        gaps = sorted(rows[k + 1]["y"] - rows[k]["y"] for k in range(len(rows) - 1))
        pitch = gaps[len(gaps) // 2]
        for k in range(1, len(rows) - 1):
            a, c = rows[k]["y"] - rows[k - 1]["y"], rows[k + 1]["y"] - rows[k]["y"]
            if 0.3 * pitch <= min(a, c) and max(a, c) <= 0.7 * pitch and 0.8 * pitch <= a + c <= 1.25 * pitch:
                rows[k]["straddle"] = True


def recenter_lines(boxes, above, below):
    """前次切割偶有行框整個往上偏了 15–60 px（基線估錯）：裁圖切掉本行的下圓點與逗號，
    卻框進半行上一行，這種行的錯誤率是正常行的 3–24 倍。鉛字排版的行距固定，所以同欄上下兩行相距
    約兩個行距、本行卻比中點高出 0.15 行距以上時，把本行移到中點，上下緣依本頁標準行高重設（記在 shift）。
    在 r4 沒訓練過的頁上實測（Claude 校正文字當答案）：
    - 兩行相距要在 1.85–2.15 個行距內。鄰行偏了 δ 時相距是 2 − δ 行距、本行看起來偏 δ/2，
      放寬到 1.7–2.3 會把真正偏掉那行的鄰行也搬走，那些行搬了反而變差。
    - 只往下移。往上移的幾乎都是鄰行偏了或章標題前後行距不同，搬了沒有變好。
    - 每欄頭尾兩行不動：沒被標成頁眉的頁眉、頁眉下的雙線框、頁碼都在那裡，行距本來就不規則
      （1160 的頁眉線框移下去框進了下一行的上半，讀成一串亂碼）。

    只動 y、y0、y1，不增減行、不改順序：recognized/<page>.json 與 Claude 標籤都以行序為鍵。
    """
    for col in (0, 1):
        rows = [b for b in boxes if b["col"] == col and not (b["dropcap"] or b["header"] or b["footer"])]
        if len(rows) < 6:
            continue
        gaps = sorted(rows[k + 1]["y"] - rows[k]["y"] for k in range(len(rows) - 1))
        pitch = gaps[len(gaps) // 2]
        ys = [b["y"] for b in rows]  # 用原始位置判斷，前一行移過不影響後一行
        for k in range(2, len(rows) - 2):
            a, c = ys[k] - ys[k - 1], ys[k + 1] - ys[k]
            if min(a, c) <= 0.15 * pitch:
                continue  # 重複框
            if 1.85 * pitch <= a + c <= 2.15 * pitch and c - a > 0.3 * pitch:
                b = rows[k]
                b["shift"] = round((c - a) / 2)
                b["y"] = (ys[k - 1] + ys[k + 1]) / 2
                b["y0"], b["y1"] = b["y"] - above, b["y"] + below
