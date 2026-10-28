#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Claude 子代理的修正寫回 recognized/<page>.json，讓 assemble.py 用修正後的文字切節。

  apply_claude.py --pages 1194 1200-1210 [--dry]

每行：text ← Claude 的結果（NFC），原本的 kraken 文字保留在 kraken_text（只在第一次套用時寫入），
並記 source="claude"。頁眉／頁腳行也照 Claude 的寫。result.json 缺的行維持原樣。
重複執行安全：kraken_text 不會被 Claude 的文字覆蓋。
"""
import argparse, json, sys, unicodedata
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import WORK  # noqa: E402
from make_strips import expand_pages  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", nargs="+", required=True)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    tot_changed = tot_lines = 0
    for page in expand_pages(a.pages):
        d = WORK / "claude_strips" / page
        if not (d / "result.json").exists():
            print(f"{page}: no result.json", file=sys.stderr); continue
        res = json.load(open(d / "result.json", encoding="utf-8"))
        rp = WORK / "recognized" / f"{page}.json"
        rec = json.load(open(rp, encoding="utf-8"))
        lines = rec["lines"] if isinstance(rec, dict) else rec
        changed = 0
        for i, ln in enumerate(lines):
            t = res.get(f"{page}_{i + 1:03d}")
            if t is None:
                continue
            t = unicodedata.normalize("NFC", t.strip())
            ln.setdefault("kraken_text", ln["text"])
            if t != ln["text"]:
                changed += 1
            ln["text"] = t
            ln["source"] = "claude"
        tot_changed += changed; tot_lines += len(lines)
        print(f"{page}: {changed}/{len(lines)} lines changed")
        if not a.dry:
            json.dump(rec, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"total {tot_changed}/{tot_lines} lines changed{' (dry run)' if a.dry else ''}")


if __name__ == "__main__":
    main()
