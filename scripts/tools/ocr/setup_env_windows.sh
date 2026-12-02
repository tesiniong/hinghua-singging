#!/bin/bash
# 在 Windows 筆電建 kraken 環境（conda env hinghua-ocr，python 3.12）。用 Git Bash 跑；可重跑，做過的步驟會略過。
#   bash scripts/tools/ocr/setup_env_windows.sh [log 檔]
# 與 DGX 的 hinghua-ocr-env 同版本（requirements-kraken.txt），差別：torch 用 CUDA 12.6 版（筆電驅動 566 最高支援 12.7），
# coremltools 沒有 Windows wheel，跟 DGX 一樣拿 Linux x86_64 wheel 的純 Python 部分（kraken 只用它讀寫 .mlmodel）。
set -u
export PATH=/usr/bin:/mingw64/bin:$PATH
LOG=${1:-/dev/stdout}
ENV=hinghua-ocr
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=${HINGHUA_OCR_ROOT:-D:/projects/hinghua-ocr}
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
CONDA=/c/ProgramData/anaconda3/Scripts/conda.exe
[ -x "$CONDA" ] || CONDA=$(command -v conda)
ENVDIR=$("$CONDA" env list | tr -d '\r' | awk -v e="$ENV" '$1==e {print $NF}')
if [ -z "$ENVDIR" ]; then
  log "conda create $ENV"
  "$CONDA" create -y -n "$ENV" python=3.12 >> "$LOG" 2>&1 || { log "FAILED conda create"; exit 1; }
  ENVDIR=$("$CONDA" env list | tr -d '\r' | awk -v e="$ENV" '$1==e {print $NF}')
fi
PY=$(cygpath -u "$ENVDIR")/python.exe
log "env at $ENVDIR, python $("$PY" --version 2>&1)"
pipi() { "$PY" -m pip install --disable-pip-version-check --no-input "$@" >> "$LOG" 2>&1; }
if ! "$PY" -c "import torch, sys; sys.exit(0 if torch.__version__.startswith('2.9.0') else 1)" 2>/dev/null; then
  log "pip install torch 2.9.0 cu126"
  pipi torch==2.9.0 torchvision==0.24.0 --index-url https://download.pytorch.org/whl/cu126 || { log "FAILED torch"; exit 1; }
fi
if ! "$PY" -c "import coremltools" 2>/dev/null; then
  log "coremltools 8.3.0 from the Linux x86_64 wheel (pure-python parts)"
  "$PY" - >> "$LOG" 2>&1 <<'PY' || { log "FAILED coremltools"; exit 1; }
import io, json, sysconfig, urllib.request, zipfile
d = json.load(urllib.request.urlopen("https://pypi.org/pypi/coremltools/8.3.0/json"))
url = next(f["url"] for f in d["urls"] if "cp312" in f["filename"] and "x86_64" in f["filename"] and "manylinux" in f["filename"])
z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(url).read()))
sp = sysconfig.get_paths()["purelib"]
names = [n for n in z.namelist() if not n.endswith(".so")]
z.extractall(sp, names)
print("coremltools extracted to", sp, len(names), "files")
PY
fi
if ! "$PY" -c "import kraken" 2>/dev/null; then
  log "pip install requirements-kraken.txt"
  pipi -r "$HERE/requirements-kraken.txt" || { log "FAILED requirements"; exit 1; }
fi
log "conda env vars"
"$CONDA" env config vars set -n "$ENV" PYTHONUTF8=1 \
  HINGHUA_OCR_ROOT="$WORK" HINGHUA_OCR_WORK="$WORK/work" HINGHUA_OCR_REPO="$WORK/repo" \
  HINGHUA_OCR_SEG=D:/projects/buc_ocr/output/json_results HINGHUA_OCR_LINES=D:/projects/buc_ocr/output/line_images >> "$LOG" 2>&1
"$PY" -c "import torch, importlib.metadata as md; from kraken.lib import models; print('torch', torch.__version__, 'cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '-'); print('kraken', md.version('kraken'))" >> "$LOG" 2>&1 || { log "FAILED import check"; exit 1; }
log "SETUP_DONE"
