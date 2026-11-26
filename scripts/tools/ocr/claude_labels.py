#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Claude 子代理的轉寫結果整理成訓練標籤，並做品質檢查。

  claude_labels.py --pages 1194 1200-1210 [-o labels/claude_labels.json]

讀 WORK/claude_strips/<page>/manifest.json 與 result.json（{id: text}），每行輸出
{"img","page","text","kraken","agree","legal","header","footer","dropcap","conf_min"}。
text 照印（含大寫漏調符），NFC。agree = 與 kraken 草稿（NFD、去前後空白）完全相同；
legal = 每個音節都在合法音節表（大寫母音後調符印在小寫母音或 n 上的照印寫法、章首小型大寫也算）。頁眉／頁腳一律不當標籤；首字放大行照常收（標籤用大寫）。
--strict 只輸出 agree 或 legal 的行（預設：全部輸出，旗標留給 build_dataset 篩）。
"""
import argparse, json, sys, unicodedata, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK, capital_tone_normal, nfd, nfc, smallcap_normal  # noqa: E402
from decode import valid_syllables  # noqa: E402
from make_strips import expand_pages  # noqa: E402

VALID = None

def syllables(text):
    t = nfd(text)
    t = re.sub(r"[0-9]+", " ", t)
    t = re.sub(r"[^A-Za-z̀-ͯṳṲⁿ\-]+", " ", t)
    out = []
    for w in t.split():
        out.extend(s for s in w.split("-") if s)
    return out

def legal(text):
    global VALID
    if VALID is None:
        VALID = valid_syllables()
    # 大寫母音開頭的雙母音，原書有時把調符印在後面的小寫母音上（Ai̍、Aū）：照印的標籤也算合法
    # 章首小型大寫（O̤ŃG）先轉回首字母大寫（O̤ńg）再判斷，調符印在 n 上的照印寫法也算合法
    return all(nfd(s.lower()) in VALID or nfd((capital_tone_normal(smallcap_normal(s)) or "").lower()) in VALID for s in syllables(text))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", nargs="+", required=True)
    ap.add_argument("-o", "--out", default=str(WORK / "labels" / "claude_labels.json"))
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--merge", action="store_true", help="與既有輸出檔合併（同 img 以新的為準）")
    a = ap.parse_args()
    out = {}
    if a.merge and Path(a.out).exists():
        out = {e["img"]: e for e in json.load(open(a.out, encoding="utf-8"))}
    stats = {"pages": 0, "lines": 0, "agree": 0, "legal": 0, "illegal_disagree": 0, "missing": 0}
    for page in expand_pages(a.pages):
        d = WORK / "claude_strips" / page
        if not (d / "result.json").exists():
            print(f"{page}: no result.json", file=sys.stderr); continue
        res = json.load(open(d / "result.json", encoding="utf-8"))
        man = json.load(open(d / "manifest.json", encoding="utf-8"))
        stats["pages"] += 1
        for strip in man:
            for ln in strip["lines"]:
                if ln["header"] or ln["footer"]:
                    continue
                t = res.get(ln["id"])
                if t is None:
                    stats["missing"] += 1; continue
                t = nfc(t.strip())
                k = ln.get("kraken_text", "")
                agree = nfd(t).strip() == nfd(k).strip()
                ok = legal(t)
                stats["lines"] += 1; stats["agree"] += agree; stats["legal"] += ok
                if not ok and not agree:
                    stats["illegal_disagree"] += 1
                if a.strict and not (agree or ok):
                    continue
                out[ln["img"]] = {"img": ln["img"], "page": page, "text": t, "kraken": k, "agree": agree, "legal": ok,
                                  "dropcap": ln["dropcap"], "header": ln["header"], "footer": ln["footer"],
                                  "conf_min": ln.get("kraken_conf_min")}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    json.dump(sorted(out.values(), key=lambda e: e["img"]), open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(json.dumps(stats), "→", a.out, len(out), "labels")

if __name__ == "__main__":
    main()
