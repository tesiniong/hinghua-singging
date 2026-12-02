"""改寫工作目錄裡資料檔內的絕對路徑，讓同一份工作目錄能在筆電或 DGX 上用。

資料集清單（dataset/*.txt）、標籤 JSON、claude_strips 的 manifest、辨識與評估結果都寫著產生當時的絕對路徑。
搬到另一台機器後先跑這支：

    python scripts/tools/ocr/rebase_paths.py --to laptop            # DGX／實驗室路徑 → 筆電路徑
    python scripts/tools/ocr/rebase_paths.py --to dgx               # 筆電路徑 → DGX 路徑（同步回 DGX 前）
    python scripts/tools/ocr/rebase_paths.py --to laptop --dry-run  # 只數，不寫

只動 .json .jsonl .txt .tsv；檔案的 mtime 保留不變。路徑前綴只在路徑邊界比對（`hinghua-singging-ocr`
不會被當成 `hinghua-singging`）。筆電與 DGX 的根目錄見下方 LAYOUT；工作目錄預設取 HINGHUA_OCR_WORK。
"""
import argparse
import os
import re

LAYOUT = {
    "laptop": {
        "work": "D:/projects/hinghua-ocr/work",
        "repo": "D:/projects/hinghua-ocr/repo",
        "buc": "D:/projects/buc_ocr",
    },
    "dgx": {
        "work": "/home/ciaadmin/siniong/projects/hinghua-ocr-work",
        "repo": "/home/ciaadmin/siniong/projects/hinghua-singging",
        "buc": "/home/ciaadmin/siniong/projects/buc_ocr",
    },
}
# 舊位置也認得：實驗室 Linux 機（已除役）與筆電舊目錄
OLD = {
    "work": ["/home/siniong/projects/hinghua-ocr-work", "D:/projects/hinghua-ocr-work"],
    "repo": ["/home/siniong/projects/hinghua-singging-ocr", "/home/siniong/projects/hinghua-singging",
             "D:/projects/hinghua-singging-ocr"],
    "buc": ["/home/siniong/projects/buc_ocr"],
}
EXTS = {".json", ".jsonl", ".txt", ".tsv"}


def build_pattern(target):
    pairs = []
    for key in ("work", "repo", "buc"):
        new = LAYOUT[target][key]
        olds = OLD[key] + [LAYOUT[t][key] for t in LAYOUT if t != target]
        for old in olds:
            if old != new:
                pairs.append((old, new))
    pairs.sort(key=lambda p: -len(p[0]))          # 長的先比，免得短前綴吃掉長的
    mapping = {old.encode(): new.encode() for old, new in pairs}
    # 前綴後面必須是路徑分隔、引號、空白或行尾
    pat = re.compile(b"(" + b"|".join(re.escape(o) for o in mapping) + rb")(?=[/\\\"'\s,\]]|$)", re.M)
    return pat, mapping


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--to", choices=sorted(LAYOUT), required=True)
    ap.add_argument("--work", default=os.environ.get("HINGHUA_OCR_WORK"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not args.work:
        ap.error("沒有 --work，也沒有 HINGHUA_OCR_WORK")
    pat, mapping = build_pattern(args.to)
    files = changed = hits = 0
    by_dir = {}
    for dp, dn, fn in os.walk(args.work):
        for n in fn:
            if os.path.splitext(n)[1].lower() not in EXTS:
                continue
            p = os.path.join(dp, n)
            files += 1
            with open(p, "rb") as f:
                data = f.read()
            new, k = pat.subn(lambda m: mapping[m.group(1)], data)
            if not k:
                continue
            changed += 1
            hits += k
            top = os.path.relpath(p, args.work).replace(os.sep, "/").split("/")[0]
            by_dir[top] = by_dir.get(top, 0) + 1
            if args.dry_run:
                continue
            st = os.stat(p)
            tmp = p + ".rebase_tmp"
            with open(tmp, "wb") as f:
                f.write(new)
            os.replace(tmp, p)
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    print(f"{'would change' if args.dry_run else 'changed'} {changed} of {files} files, {hits} paths → {args.to}")
    for k, v in sorted(by_dir.items(), key=lambda x: -x[1]):
        print(f"  {v:6d}  {k}")


if __name__ == "__main__":
    main()
