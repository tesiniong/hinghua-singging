# 羅馬字經文 OCR

用 1912 年原書掃描頁自動辨識平話字經文，產生可填入 `data/rom.txt` 的候選文字與校對報告。
原書只有羅馬字，所以這條流程只處理羅馬字；漢字仍由人工轉寫。

## 為什麼要自己訓練

平話字約 22% 的字元是變音符號（U+0324 下圓點、U+030D、U+0304、U+0302、U+0301、U+207F）。
通用 OCR 的字元表沒有這些符號，零樣本的錯誤率有下限：

| 系統（零樣本，1,202 行人工標註，創世記 1–8 章） | CER 含符號 | CER 去符號 |
|---|---|---|
| EasyOCR en | 46.7% | 34.6% |
| PaddleOCR PP-OCRv5 server | 24.4% | 10.9% |
| PaddleOCR latin PP-OCRv5 mobile | 21.2% | 7.9% |
| Qwen2.5-VL-3B（本機視覺語言模型） | 42.8% | 32.1% |

字母骨架已達九成二，差距全在符號，所以用行圖訓練一個專用的 kraken 模型。
訓練資料不必人工標註：把 PaddleOCR 的輸出對齊到 `rom.txt` 已錄入的經文，
還原出帶符號的行標籤，與人工標註比對有八成整行一致、CER 4%。

目前的模型 `hinghua_pages3_best.mlmodel`（三階段訓練、兩次續訓，見下）配合受限 beam 解碼，
在保留的測試頁（0017–0022，標籤抄自 rom.txt 的 516 行）行級 CER 0.83%、整行全對 82%（貪婪解碼 1.05%／77%）；
拿已錄入的創世記 1–20 章做端到端評估（辨識＋切節，440 節；四福音書的數字見「切節」）：

| 指標 | 最初（貪婪解碼） | 現行（`hinghua_pages3_best` + 受限 beam 解碼 + 修正裁圖） |
|---|---|---|
| 逐節 CER（含切節錯誤） | 3.5% | 1.1% |
| 整節完全正確 | 59% | 74% |
| 兩個字元以內可修好 | 82% | 92% |

四福音書對既有正本：馬太 517 節 CER 1.8%／整節 65%／兩字元內 91%，馬可 1.3%／76%，約翰 1.1%／72%／95%。

之後再用 Opus 子代理校正的標籤續訓（見「Opus 子代理校正迴圈」）。r2 是最後一個照規定過閘門的模型：
測試頁貪婪 0.63%／整行 84.3%、beam 0.51%／86.8%；端到端創世記 1–20 逐節 0.96%／整節 82%，馬太 1.62%，馬可 1.21%，約翰 1.03%。
使用者之後決定採用只因馬可一節被擋下的 r4 第 3 epoch。現役是過閘門的 `hinghua_r5_best.mlmodel`（測試頁 0.42%／0.34%，標籤修正後的數字，見「Opus 子代理校正迴圈」的續訓結果）。
下面各節的數字與指令仍以 `hinghua_pages3_best` 為準，換成現役模型即可。

印刷清晰的章節逐節 CER 在 1% 上下，磨損頁（創世記 6–10、18）明顯較差。

## 素材與目錄

行圖、模型、辨識結果都在 repo 外，位置用環境變數指定（見 `scripts/tools/ocr/common.py`；筆電的 conda env
`hinghua-ocr` 啟用時自動設好，見「筆電環境」）：

| 內容 | 筆電 | DGX | 環境變數 |
|---|---|---|---|
| 行圖 `<page>/<page>_line_NNNN.png`（138,334 張，kraken 版面切割） | `D:\projects\buc_ocr\output\line_images\` | 沒有 | `HINGHUA_OCR_LINES` |
| 版面切割 JSON `<page>.json`（與行圖同序，含座標） | `D:\projects\buc_ocr\output\json_results\` | `~/siniong/projects/buc_ocr/output/json_results/` | `HINGHUA_OCR_SEG` |
| 工作目錄：`labels/`、`dataset/`、`models/`、`recognized/`、`orch/` | `D:\projects\hinghua-ocr\work\` | `~/siniong/projects/hinghua-ocr-work/` | `HINGHUA_OCR_WORK` |
| repo（`ocr-pipeline` 分支的 worktree） | `D:\projects\hinghua-ocr\repo\` | `~/siniong/projects/hinghua-singging/` | `HINGHUA_OCR_REPO` |

PaddleOCR 只有舊式 `make_labels.py`（不帶 `--from-recognized`）用得到，兩台機器都沒裝。

## 流程

```bash
R=~/projects/hinghua-singging/scripts/tools/ocr          # 或 worktree 的路徑
K=~/miniconda3/envs/hinghua-ocr/bin                      # kraken 所在環境
cd ~/projects/hinghua-ocr-work
python $R/make_labels.py                                 # 舊行圖：PaddleOCR 對齊 rom.txt → labels/auto_labels.json
python $R/build_dataset.py                               # → dataset/{train,val,test}/、train.txt、train_digits.txt
$K/ketos -d cuda:0 --workers 4 train -f path -t dataset/train.txt -e dataset/val.txt \
    -u NFD -B 16 -r 0.001 --augment --lag 10 --min-epochs 20 -o models/hinghua     # 第一階段（約 45 分鐘）
$K/ketos -d cuda:0 --workers 4 train -i models/hinghua_best.mlmodel -f path \
    -t dataset/train_digits.txt -e dataset/val.txt -u NFD -B 16 -r 0.0003 --augment \
    --lag 5 --min-epochs 3 -o models/hinghua_ft                                     # 第二階段：加強節號數字
python $R/make_labels.py --page-crops                    # 整頁裁切版的行圖與標籤（與辨識時同一套裁法）
python $R/build_dataset.py --page-crops                  # → dataset/pages_{train,val,test}/、pages_train_digits.txt
# 有了自家模型後改用它的辨識結果對齊（需先對已錄入的頁跑過 recognize.py），能對上更多行：
python $R/make_labels.py --page-crops --from-recognized  # → labels/auto_labels_pages_recognized.json
python $R/build_dataset.py --page-crops --from-recognized
$K/ketos -d cuda:0 --workers 4 train -i models/hinghua_ft_best.mlmodel -f path \
    -t dataset/pages_train_digits.txt -e dataset/pages_val.txt -u NFD -B 16 -r 0.0003 --augment \
    --lag 5 --min-epochs 4 -o models/hinghua_pages                                  # 第三階段：適應整頁裁切
$K/python $R/decode.py -m models/hinghua_pages3_best.mlmodel --manifest dataset/pages_test_auto.txt \
    --labels dataset/pages_test_auto_labels.json --lm-weight 0.7 --oov-penalty 6   # 貪婪與 beam 的 CER，比較模型用這組（標籤抄自 rom.txt）
$K/python $R/recognize.py -m models/hinghua_pages3_best.mlmodel --manifest dataset/pages_test.txt -o recognized/test.json
python $R/evaluate.py recognized/test.json               # 前次人工標註的 454 行；少數行框與標註對不上，CER 偏高，只看整行全對
$K/python $R/recognize.py -m models/hinghua_pages3_best.mlmodel --pages 0028-0048
python $R/assemble.py --book Genesis --chapters 21-33            # 只寫報告
python $R/assemble.py --book Genesis --chapters 1-20 --evaluate  # 拿已錄入的章節做端到端評估
python $R/assemble.py --book Genesis --chapters 21-33 --write    # 填入 rom.txt 的空節，並記進 data/ocr-draft.json
python scripts/build_all.py
```

`load_rom_verses()` 預設**不含** `ocr-draft.json` 列出的草稿節，所以標籤、音節詞表與 `--evaluate`
都只用人工正本；草稿是模型自己的輸出，拿來當標籤等於把辨識錯誤學回去。

三個訓練階段各解決一件事：第一階段學字母與符號；第二階段把含數字的行重複三次，
因為上標節號是小字，只認得 89% 的節號，微調後到 99%；第三階段換成與辨識時完全相同的
整頁裁切行圖，因為前次切割的行圖與整頁裁切的分布不同，同一個模型在後者上的錯誤率高四倍。
`recognize.py` 也不再用舊行圖，而是從整頁圖裁切：找欄線（先看二維的「長垂直黑段」，實線欄線再斜再斷續
都是整頁最長的垂直結構；只有淡虛線的頁面退回一維輪廓，在兩欄文字塊內緣之間找孤立的尖峰——不能只看
墨量，齊行排版的文字邊緣很黑，文字裡也偶有比欄線更長的直筆畫）、塗掉欄線（只塗與欄線峰值相連的深色直欄：
每行首字母的筆畫也在同一直欄，但與欄線之間有白隙）、把被切碎的行框合併、靠欄線一側以欄線為界、外側往外
放一個音節寬（切割多邊形不一定包到行尾孤立的短詞）、以基線撐到標準行高，再貼著墨跡裁切。
這幾步做錯的後果都是「行尾或行首少一個短詞」，而且會經由自動標籤傳給模型，所以改動後要重跑辨識與標籤。前次切割偶爾整行漏掉（四福音書 141 頁裡有 13 頁，
最嚴重的一頁漏了 16 行，整章開頭就不見），所以 `page_lines` 最後有一步 `fill_line_gaps`：
同欄相鄰兩行的距離超過行距 1.7 倍時，在缺口裡對該欄做墨跡的水平投影，把有墨的段落補成行
（太高的段落依行距在墨量最少處切開）；缺口裡沒有墨（書卷結尾的空白）就不補。
段落數少於行距推算的行數時，一定有兩行黏在一起，就算段落不到單行墨跡高的 1.4 倍也要切開
（以前沒切：1167 缺口裡兩行讀成一串亂碼，切節後塞進馬太 12:44）。這條改動讓 22 頁多出 1–2 行，
其中 4 頁 Claude 校正頁（1221、1317、1351、1445，正是「一框兩行」的頁）的行號依新框重排過，
Claude 抄在一起的兩行依圖拆開（`orch/fb_20261104/remap_claude_pages.py`）。

前次切割也有行框整個**往上偏**半行左右的（基線估錯，全本約 2%）：裁圖切掉本行的下圓點與逗號，卻框進半行上一行。
`page_lines` 的 `recenter_lines` 把這種行移回上下兩行的中點（只動垂直位置，行數與行序不變，
`recognized/`、Claude 標籤、`exclude_ids.txt` 都以行序為鍵）。條件與實測見「行框垂直偏移」。

還有一種框跨在上下兩行之間、各框進半行（全本 104 個、93 頁，多半在章首放大字母旁）：讀出來是兩行各半的亂碼
（1216 的馬可 16:1 多出「Buah-na-ṳ̍h na-ṳ̄ng geo̍, ngang-」），Claude 頁上則常把真正那一行當成重複框清空。
`page_lines` 最後的 `flag_straddles` 把「同欄上下兩行彼此約一個行距、本框離兩邊都約半個行距」的框標成 `straddle`，
`recognize.py` 對它輸出空字串，不刪框（行數不變）。Claude 頁上的這種框，文字搬到真正那一行、id 加進 `exclude_ids.txt`
（`orch/fb_20261104/fix_straddles_claude.py`）。

## 解碼：只出合法音節

kraken 預設逐格取最大機率（貪婪解碼），會吐出 `da̤̍u̍h`（兩個調符）這種不可能的音節。
`decode.py` 改用 prefix beam search：合法音節（`data/hinghua-finals.txt` 的 230 個韻母＋聲調 × 15 個聲母
＝ 3,420 個）做成字首樹，每條路徑記住目前音節走到哪個節點，離開字首樹扣分（不是禁止：頁眉、
人名偶爾會有集合外的拼法），音節收尾時加上 `lm_weight × log P(音節 | 前一音節)`，bigram 從正本
3.7 萬個音節估（絕對折扣後退到 unigram）。每個音節另有一個插入獎勵抵銷 LM 的平均成本，否則
權重一高解碼器就會漏掉行首行尾的短音節。大小寫不管；數字、標點、空格、連字號是音節邊界。

在 515 行測試集上（bigram 排除測試頁的經節）：

| 解碼（`hinghua_pages2_best`，當時的測試集） | CER | 整行全對 |
|---|---|---|
| 貪婪 | 1.26% | 73.8% |
| 只限制合法音節（lm_weight 0） | 1.20% | 74.6% |
| 限制＋bigram，lm_weight 0.7 | 1.03% | 78.3% |

（現行 `hinghua_pages3_best` 在修正後的測試集：貪婪 1.05%／76.7%，beam 0.83%／82.0%。）

修掉的多是調符與行尾少一個字母；剩下的錯多在人名、l／i 這類 LM 幫不上的地方。

**節號數字**另外處理（`decode.rescore_numbers`）。上標節號是小字又常磨損，模型會自信地把 8 讀成 3、
20 讀成 0，音節的字首樹管不到數字。改成解碼後重評分：一行裡每段數字，取它在時間軸上佔的區間
（前後鄰字的發射格之間），對該頁**可能出現的每個節號**用 CTC 前向演算法算機率，集合外的讀法扣
3 nats 的先驗（影像證據夠強時仍可保留，頁眉頁碼行不做）。候選集合是頁面對應表給的節號範圍前後各放寬
三節，加上章號。再加一層頁內順序偏置：行框已依閱讀順序排好，接在上一個節號後面 1–3 的候選加 `SEQ_BONUS`。

| 測試集 169 行含數字，整段數字全對 | |
|---|---|
| 貪婪／beam（原本） | 85.2% |
| ＋預期節號重評分 | 87.0% |
| ＋頁內順序偏置（`SEQ_BONUS` 4） | 92.3% |

端到端「節號讀作 …」的旗標：創世記 33 → 14、馬太 13 → 4、約翰 4 → 2、歷代志上 5 → 2；
逐節 CER 與整節正確率同步小幅改善（歷代志上整節 75.9% → 77.8%）。
每段數字的候選與後驗寫進 `recognized/<page>.json` 的 `nums`，校對時可看模型在猶豫什麼。
註：這些後驗也試過直接餵給切節的對齊成本（取代編輯距離），六卷評估都變差——模型讀錯時往往很有把握，
只信後驗會把正確的節號判成不可能，反而多出雜訊數字與漏節，所以 `assemble.sub` 仍用編輯距離。
`recognize.py` 預設用它（`--decoder greedy` 可切回），一行約 10 ms；建 bigram 時排除目標頁上已錄入的
經節，評估才不會看過答案。端到端（辨識＋切節）在馬太福音 517 節正本上，換解碼那一步：逐節 CER
2.5% → 2.3%、整節正確 54% → 61%、兩字元內可修好 82% → 85%。

## 切節

上標節號在磨損頁面上幾乎是隨機誤讀（尤其單位數），單靠數字序列切不準。
`assemble.py` 用三個線索一起決定：

1. 頁面對應表給出本頁應出現的節號序列（起始節號到下一頁起始節號之前），章標題視為第 1 節的標記。
2. 觀察到的數字與預期序列做編輯距離對齊：數字相同 0 分、差一位數 0.5 分、後面接大寫字母較可信。
3. `han.txt` 的字數等於羅馬字的音節數（創世記 440 節中 396 節完全相等），所以切出來的每節
   長度必須符合漢字版字數；節號完全沒讀出來時，也照字數把併在一起的經文切開。

已有人工正本的節，正本的音節數也當長度線索用（同一個機制）：馬太福音對 517 節正本的逐節 CER
由 11.5% 降到 2.5%。但這個數字對「已知的節」偏樂觀，所以另做保留實驗（藏起長度線索再評估）。

沒有漢字版的章節改用**和合本的字數**當軟性線索：`cuv_lengths.py` 從 eBible.org 的新標點和合本
（公有領域）算出每節漢字數，存成 `data/cuv-verse-lengths.json`；`assemble.py` 換算成音節數
（0.849 × 字數 + 1.7，1,512 節正本擬合，平均差 3.3 音節、九成在 7 音節內）。因為不精確，
對齊時容差放寬（4 + 20%）、單節成本上限 1.0——和合本與本書偶有節的劃分不同（約翰 5:3–4、
古卷缺的節），推估離譜時不能壓過節號本身的證據；和合本字數不到 4 字的節與節數不同的章不用。
節號沒讀出來時，併在一起的經文照推估位置切開，切點吸附到最近的句末標點。
保留實驗（人工正本的章節，把漢字版與正本的長度全部藏起來，模擬沒有任何線索的書卷）：

| 逐節 CER，無任何長度線索 | 沒有和合本線索 | 有 |
|---|---|---|
| 創世記 1–20（440 節） | 2.1% | 1.1% |
| 馬太（517 節） | 2.7% | 1.8% |
| 馬可（49 節） | 3.0% | 1.6% |
| 約翰（149 節） | 2.1% | 1.1% |
| 哥林多前書（62 節） | 4.8% | 2.0% |
| 歷代志上（108 節） | 9.2% | 2.4% |

有精確線索（漢字版或正本）的節結果不變；併入鄰節而空白的節由 10 個減到 2 個。

| 腳本 | 做什麼 |
|---|---|
| `common.py` | 路徑、NFD 叢集切分、去符號比對、向量化的半全域對齊、頁面↔經節對應、行的閱讀順序 |
| `make_labels.py` | 只處理 `rom.txt` 已有經文的頁面；對齊後吸附到詞界，行尾斷詞保留連字號；同欄相鄰兩行的標籤之間空出字（對齊用的 OCR 漏讀了行尾或行首的短詞）時兩行都不收（見「訓練資料從哪裡來」）；貼著缺文邊界或長度差太多的行捨棄。也把前次的人工標註分類（`ok`／`offbyone`／`bad`） |
| `build_dataset.py` | 測試集固定用人工標註過的 0017–0022 頁；其餘自動標籤隨機切 8% 當驗證集；另產生數字加重清單 |
| `recognize.py` | 逐頁辨識：偵測欄溝並塗掉欄線、把前次切割被欄線切碎的行框合併、補回切割漏掉的行、從整頁圖裁行，交給 `decode.py` 解碼，輸出每行文字與信心，並標記頁眉、頁碼、放大字母；kraken 去彎曲失敗的行補白邊重試（否則整行無聲消失） |
| `decode.py` | 受限 CTC beam search：只走合法音節的字首樹，加正本音節 bigram；解碼後把節號數字放回該頁預期的節號重評分（`--digits` 量測、`--seq-bonus`／`--digit-prior` 調參） |
| `evaluate.py` | 含符號／去符號 CER、整行正確率、最常見混淆 |
| `assemble.py` | 丟掉頁眉頁碼、接回行尾連字號、依內文節號切節（用頁面對應表的起始節號校正、容忍上標數字誤讀、漢字版／正本／和合本的長度線索）、章標題轉 `## N`，填入既有的空節號行（人工錄到一半的章會補上其餘節號行）並記進 `ocr-draft.json`；`--evaluate` 與已錄入的人工正本比對；`--no-prior` 不用和合本線索 |
| `cuv_lengths.py` | 從和合本 USFM 算每節字數 → `data/cuv-verse-lengths.json`（已提交，來源檔不在 repo；只在換版本時重跑） |
| `draft.py` | 管理 `ocr-draft.json`：列出、校對完清除、找過時標記 |
| `apply_proofread.py` | 把校對者對 `proofread.html` 的決定（哪些節照 OCR 改、只改第幾項）套用到 `rom.txt` |
| `../check_rom_syllables.py` | 正本裡不合法的音節；`--html` 附 OCR 讀法與掃描裁圖 |
| `proofread.py` | 反過來用模型校對人工正本：逐節比對 git 已提交的 `rom.txt`，差異分 A（疑似正本打錯）、B（需看圖判斷）、C（多半 OCR 錯）、D（標點空格），輸出附掃描裁圖的 HTML |

`page-ocr-results.json` 記的是每頁第一個「節號」，頁首通常還有前一節的尾巴；
對齊與組裝都已把前一節納入。這張表也決定解碼時的節號候選集合（`common.page_numbers`），
所以表錯了會連辨識一起錯——新書卷開跑前先確認該卷各頁的起始節號遞增。

## 訓練資料從哪裡來、怎麼變多

標籤全部來自人工錄入的 `rom.txt`，圖來自兩處：第一、二階段用前次專案切好的行圖，
第三階段用整頁裁切的行圖。前次的 1,202 行人工標註只當測試集，沒有拿去訓練（第一階段混進 2 行，可忽略）。
沒錄入的章節沒有標籤，所以沒用到（之後由 Claude 校正的頁補上，見「Opus 子代理校正迴圈」）。

**行與行之間的缺字。** 對齊用的 OCR 漏讀行首或行尾的短詞時，兩行標籤之間會空出一段。以前一律補到前一行的行尾，
但漏的常是下一行的行首（0826 的 lē?、0022 的 i,）：前一行的標籤多了圖上沒有的字、下一行少了圖上有的字，
連測試頁的標籤都這樣錯（模型讀對反而算錯）。現在這種兩行都不收（全部 22 處、44 行；清單在 `labels/gap_events.json`）。
試過用模型的 CTC 機率判斷缺字屬於哪一行，但模型在訓練頁上背了錯的標籤，對漏掉的字非常有把握地判「不存在」
（0826 那行不含 lē? 的 log 機率 −0.01、含 lē? 的 −44），判斷不了。

**正本打錯會經由標籤傳給模型。** 正本漏字（馬太 9:6 的 ciūgah、8:15 的 cehbang、2:20 的 i̍ng-ngiāngg a̍-dí）讓那幾行的標籤
少了圖上有的詞，模型在這些訓練過的行上就照背、漏讀。反向校對（`proofread.py`）用的正是在正本上訓練的模型，
所以這類錯它看不出來；在沒訓練過的頁上，r4 漏讀行首或行尾整詞的情形很少（測試頁 516 行 0 次漏行首、1 次漏行尾，
那 1 次其實是上述的標籤錯）。同一句話在一頁裡重複出現時（創世記 11 章的家譜），各行獨立對齊也可能對到別處
（0019 有一行的節號標成 16，實為 18）。

對齊時只收 OCR 與正本夠像的行，所以已錄入頁面上的行也不是全都用上。
拿 PaddleOCR 的輸出對齊，123 頁得到 4,686 行；改拿自家模型的辨識結果對齊
（`make_labels.py --page-crops --from-recognized`，需先對這些頁跑過 `recognize.py`）得到 4,792 行，
只多 2%——瓶頸是已錄入的頁數，不是對齊。OCR 草稿的頁不算在內（見上）。
要再增加資料有三條路，由易到難：

1. **重新對齊**：如上，一個指令，再跑第三階段訓練即可。做過兩次：`hinghua_pages2_best`（4,792 行、從
   `hinghua_pages_best` 續訓）只小幅改善；`hinghua_pages3_best` 則是在修好裁圖幾何、標籤補回行尾短詞、
   大寫加調符的行加重三倍（`pages_train_boost.txt`）之後從 `pages2_best` 續訓，測試 516 行貪婪 CER
   1.26% → 1.05%、beam 1.04% → 0.83%，而且行尾的 ē、Î- 終於讀得出來。
2. **校對過的 OCR 章節變成新正本**：每校完一章（`draft.py --clear`），它所在的頁就能產生新標籤；同時 `assemble.py` 的長度線索也需要該章的漢字版。
3. **未錄入頁面的自我訓練**：用模型的高信心輸出當假標籤。還沒做，風險是把模型的錯誤學進去，要用音節表過濾。

重訓的指令是「訓練」一節裡第三階段那兩行，把 `-i` 換成目前最好的模型即可，不必從頭訓練。

## 之後要跑新章節時

```bash
conda activate hinghua-ocr                       # 筆電；DGX 是 source ~/siniong/projects/env.sh
cd D:/projects/hinghua-ocr/work; R=../repo/scripts/tools/ocr
python -c "..."                                  # 用 assemble.pages_for 查該章節所在頁碼，或直接看 page-ocr-results.json
python $R/recognize.py -m models/hinghua_r5_best.mlmodel --pages 0049-0071
# 頁數多時分批並行（例如每 12 頁一個程序），一頁約 10 秒
python $R/assemble.py --book Genesis --chapters 34-50            # 先只看報告
python $R/assemble.py --book Genesis --chapters 34-50 --write    # 確認後填入空節
python <repo>/scripts/build_all.py
```

條件：書名已在 `scripts/book_info.py`、`page-ocr-results.json` 有那些頁的起始節號、`rom.txt`
已有該卷的書名行（章節骨架缺的會自動補；66 卷的書名行都在）。頁面對應表偶有打錯（章數少一位、
書名寫成前一卷），先用辨識結果核對該卷各頁的節號序列是否遞增。填入後在網站上對照 📖 圖示校對，改完再 commit。

## 印刷勘誤：原書印錯、正本照規範寫

原書大寫字母上的調符常漏印（I-seh-le̍h、A-láng）。ló̤ng-cô̤ng 以前當成印錯、正本寫 lô̤ng，使用者看圖後判定四處都是
ló̤ng（全書一律 ló̤ng），正本已改、勘誤表的兩條已刪。大寫母音開頭的雙母音，原書有時把調符印在後面的小寫母音上
（Ai̍、Aū、A̤ú），不固定：抽看 56 處，A̍i 約 49 處印在 A 上、17 處印在 i 上，同一卷相鄰幾頁兩種都有。
這種照印當訓練標籤（`claude_labels.py` 視為合法；`make_labels.py` 在對齊用的 OCR 也讀成照印寫法時跟著照印），
填草稿時 `assemble.normalize_capitals` 移回規範寫法（A̍i、Āu）並加旗標。正本 `rom.txt`
維持規範寫法，模型則應照圖上印的讀，不能學會「補調符」。兩邊的橋是 `data/print-errata.tsv`
（書、章:節、原書印法、規範寫法；`*` 表示全部）：

- `make_labels.py` 做訓練標籤前把那些節換回印法；`proofread.py` 比對前也換回，OCR 讀到印刷的樣子就不算差異。
- 填新章節時 `assemble.py` 反過來把印法改成規範寫法：勘誤表裡 `*` 的條目直接換；大寫開頭又沒調符的音節，
  若正本從未這樣寫、且只有一種帶調符的寫法（`capital_lexicon`），就換成那個寫法，並加旗標
  「依正本詞表改成規範寫法」讓校對者知道。兩種寫法都出現過的（如 Ca̤uⁿ）不動。
- 逐節的漏調符不必一一列進勘誤表，只有 `assemble.py` 的詞表規則判斷不了、或不是大寫漏調符的才要列。

## 辨識草稿

OCR 填入的經文可以先上線，但要讓讀者看得出來它還沒校對。機制：

- `assemble.py --write` 把填入的節連同校對旗標記進 `data/ocr-draft.json`（格式見 [data-format.md](data-format.md)）。
- `bible_data.py` 據此在 `bible_data.json` 的節上加 `rom_draft`、章上加 `draft_verses`；
  網站在經文、章節選單與搜尋結果標示「OCR 辨識草稿，未經校對」，有旗標的節另加 ⚠。
- `rom_to_han_dict.py`、`homophone_table.py` 略過草稿節；`load_rom_verses()` 也不把草稿當正本。
- 換了更好的模型或解碼器想重跑已填過的章節：`assemble.py --write --overwrite-draft` 會把仍在草稿清單裡的節
  換成新結果（已校對、已從清單移除的節不動）。
  新結果是空字串的節**不會被清掉**，留著舊草稿與舊旗標；這時若鄰節吞了它的經文，同一段字會出現兩次。
  重寫後要找「新輸出為空、`rom.txt` 仍有舊草稿」的節，看鄰節有沒有重複（r5 重寫時 6 節，見 status-history）。
  `han.txt` 若把兩節併成一節（例如創世記 18:27–28 原本就是這樣），長度線索會把兩節的羅馬字也併在一起。
- 校對流程：對照 📖 掃描頁改 `rom.txt`，改完一章就 `python scripts/tools/ocr/draft.py --clear Genesis 21`
  （也可指定個別節 `21:5 21:7-9`），再跑 `build_all.py`。`draft.py` 不帶參數列出各卷草稿數，
  `--list Genesis 21` 看該章旗標，`--check` 找出指到空節的過時標記。

沒有漢字版的書卷（四福音書幾乎都沒有）切節只靠節號序列與和合本推估的長度，所以「節號未辨識出」與
「節號讀作 …」這類旗標在草稿裡特別重要，校對時先看有 ⚠ 的節。

## 校對報告

`assemble.py` 在 `recognized/<書>_<章>-<章>_report.md` 列出需要注意的節：

| 旗標 | 意思 |
|---|---|
| 首節（首字放大） | 章首第一字是放大字母，切割常出問題，一律核對 |
| 節號未辨識出 | 該節經文可能併進前一節；有長度線索時會照線索切開（「依長度線索切分」精確、「依和合本字數推估切分」只是估的） |
| 音節數與漢字版差／與和合本推估差 | 切出來的長度與線索不符（後者只標離譜的），多半是切節位置錯 |
| 文中出現非預期數字 | 節號可能誤讀，需核對切節位置 |
| 含詞表外音節 | 音節不在 `rom.txt` 已錄入的 1,200 個音節內，八成是辨識錯誤 |
| 低信心 | 該節某行的平均信心低於 0.6 |
| 頁面對應表預期… | 頁末所在節與 `page-ocr-results.json` 不一致，可能漏節或該表有誤 |
| rom.txt 已有內容／已有 OCR 草稿，不覆寫 | 該節已填過，本次不動；後者表示現有內容是之前的草稿 |

沒有旗標的節仍可能有錯，只是機率低；建議校對時對照 📖 圖示開啟的掃描頁。

## 校對正本（反向校對）

`proofread.py` 拿 OCR 結果逐節比對人工正本，差異分 A（疑似正本打錯）、B（需看圖）、C（多半 OCR 錯）、
D（標點空格），輸出附掃描裁圖的 `recognized/proofread.html`。校對流程：

1. 校對者看報告，寫一個決定檔：一行一節，`創世記 3:3` 表示該節「差異」欄每一項都照 OCR 改，
   `創世記 4:23<TAB>3` 表示只套用第 3 項（依差異欄順序），沒列的節不動。
2. `python scripts/tools/ocr/apply_proofread.py decisions.txt` 乾跑看會改什麼，確認後加 `--write`。
3. `python scripts/build_all.py`，rom.txt 與生成檔一起 commit。
4. 原書本身印錯、正本要保留規範寫法的，寫進 `data/print-errata.tsv`（見「印刷勘誤」）。

`scripts/tools/check_rom_syllables.py --html recognized/syllable_check.html` 另列出正本裡不合法的音節
（多個調符、調符位置、漏連字號），附 OCR 讀法與裁圖，用同樣方式校對後直接改 rom.txt。

`recognized/rules_20261029.html`（`orch/recenter/make_rules.py` 產生）是給使用者定規則的四題，使用者的決定
（也寫進子代理提示 `orch/prompt_template.txt` 的 DAMAGED TYPE 一條）：

1. **看起來像錯字的，多半是字形受損，不是印錯**：h 下方兩道襯線黏在一起像 b（像 b 的 h 右下角是直角，真的 b 是圓的）、
   n 下方襯線黏住而上方斷開像 u、母音旁的污漬像尖音符（真的尖音符即使印不清楚也在字母正中，不會偏右）。
   寫本意（beh-céng、Io̤h-hāng、cheoh、cái-néng、da̤u̍h），**標籤也寫本意、進訓練**——模型應該學會認這些字。
   連字號照同樣的「痕跡」原則（2026-11-26 定）：看得到一點殘跡、或間距明顯比詞間空格窄，就寫連字號（民數記 26:29 的
   「Mâ gih saⁿ」寫 Mâ-gih）；乾淨、跟一般詞間空格一樣寬的照印寫空格——有些詞組本書兩種寫法都有（hôi-sa̤u 93 次、hôi sa̤u 75 次），
   不能只憑文意補。正本要不要統一，之後用全書統計列清單（一面倒的詞組約 400 種）再決定。
   這類問題有聚集性：同一頁（或同一頁的上半、下半）要嘛很多、要嘛幾乎沒有，跟該頁的掃描狀況有關。
2. 符號還留一點痕跡的照痕跡補（díng 的尖音符只剩短短一點、dā̤u 的下圓點只剩一點）；完全沒有痕跡的（sing-li／sing-lî）
   使用者也拿不定，草稿暫寫規範寫法 sing-lî、不進訓練。
3. 殘缺的符號照剩下的形狀判斷：揚抑符剩右半仍是揚抑符（GUÂ、Bî），長音符左上多一道豎著的污漬仍是長音符（duā）。
4. 節號印錯或磨損：辨識結果寫序列上的節號、印法存在 `printed_text`、不進訓練。
5. 大寫母音後面的調符（後來追問的）：原書有時印在後面的小寫母音上，標籤照印，正文寫規範寫法（見「印刷勘誤」）。
   ló̤ng-cô̤ng 一律照印 ló̤ng；1200 的「tíu」是 táu（a 的左半太細被吃掉）。
   大寫母音後接 n 時，調符有時印在 n 上（撒母耳後書 19:23 的 O̤ńg，同頁 19:11 卻印在 O 上；In̍g、An̍g、E̤ńg、Ṳn̂g）。
   2026-11-26 定：**標籤照印、進訓練**，`common.capital_tone_normal` 在填草稿時移回母音（Ó̤ng）。n 上有調符本來也可能是對的
   （成音節的 n̄g），所以只在照印寫法不合法、移回後合法時才移。Opus 頁上原本被移回母音並排除訓練的 17 行已改回照印、放回訓練
   （`orch/relabel_1126/`）。解碼器的字首樹沒有收這些照印寫法（Ai̍ 也沒有），離開字首樹會扣分；r7 之後看模型讀不讀得出來再決定要不要加。
6. **章首放大字母＋小型大寫**（2026-11-26 定）：每章第一個音節印成兩行高的放大首字母，其餘字母是小型大寫（IO̤H-seh、NN̄G gá̤、O̤ŃG），
   後面的音節是小寫。以前標籤寫一般大小寫（Io̤h），等於要模型把大寫字形讀成小寫，r5 在章首行約三分之一讀錯（Le̍h 讀成 Iu、Nn̄g 讀成 Ng）。
   **標籤照印寫全大寫**：Opus 頁的章首行（`orch/golden/chapter_first.py`：章標題後、行圖左側有放大字母，593 章找到 570）改了 417 行；
   人工正本的標籤由 `make_labels.py` 把第 1 節第一個音節轉大寫（詩篇除外，詩篇的第 1 節是題目）。
   填草稿時 `assemble.py` 對每章第 1 節（詩篇另含第 2 節）用 `common.smallcap_normal_first` 把第一個音節轉回首字母大寫，`proofread.py` 比對前也轉。
   只轉第一個音節：經文中也有整句全大寫的刻字（出埃及記 28:36、39:30 的 SIÁⁿ-SI̍NG HŌ̤NG-SEŌ Á̤-HÓ̤-HUA），照印。

已套用的頁與行見 `orch/fb_20261104/apply_rules.py`。

## Opus 子代理校正迴圈

沒有人工正本的頁，用 Claude Code 的 Opus 子代理看行圖修正 kraken 草稿（「B 模式」）：子代理只看切條圖與
該行草稿，不看任何正本。創世記測試頁 172 行上 kraken 單獨 CER 0.67%／整行 82.6%，B 模式 0.43%／89.5%；
從零看圖轉寫反而較差（0.85%）。修好的行同時是新草稿與新訓練標籤，模型變好後再用它重辨識其餘頁，循環。

每兩頁一個子代理，一個週期：

```bash
source ~/siniong/projects/env.sh                       # DGX；見「DGX 環境」
python $R/make_strips.py --pages 1194 1197             # → claude_strips/<page>/strip_NN.png（每條 8 行，1×）＋ manifest.json
# 派子代理：Agent 工具，general-purpose、model opus，提示範本 hinghua-ocr-work/claude_prompt_B.md
#   （{{PAGES}}、{{DIR}}；orch/prompt_template.txt 是實際用的版本，多一條「scratchpad 用子資料夾」）
#   子代理寫 claude_strips/<page>/result.json（id → 修正文字）與 changes.json（改了哪些、理由）
python $R/claude_labels.py --pages 1194 1197 --merge   # → labels/claude_labels.json（含 agree／legal 旗標）
python $R/apply_claude.py --pages 1194 1197            # 修正寫回 recognized/<page>.json，source=claude，原文留在 kraken_text
```

派工、監看、重訓的膠水程式在工作目錄的 `orch/`（不在 repo；`orch/RUNBOOK.md` 是操作手冊）：

- `orch.py`：佇列與狀態（`next`／`prep`／`sent`／`status`／`finish`／`allow`／`progress`）。`allow` 依 `PACE.txt`
  （每小時頁數）算滾動 60 分鐘內還能送幾頁；`finish` 做上面最後兩步，result.json 缺超過 3 個 id 就退回重派。
- `wait_slot.sh`：背景等候，有空檔（SLOT）、子代理卡住（STALE：result.json 與 transcript 都不動）或訓練出錯時返回。
  監看一律看檔案，不信子代理的口頭進度。
- `fix_dups.py`、`fix_heads.py --apply`：子代理常把重複的放大首字框抄成兩次、把沒標記的頁眉當內文；
  前者把重複行清空，後者把頁眉行標成 header 並排除訓練。寫草稿前全部重跑一次。
- `exclude_ids.txt`：不進訓練的行（一框兩行、重複框、符號落在框外、子代理不確定、靠節號序列硬猜的數字、原書印錯）。
  `train_round.py` 另外用理由欄的關鍵字（uncertain、crop、forced by sequence…）排除。
  2026-11-18 起子代理每頁另寫 `flags.json`（header／footer／clipped／blank／uncertain 的 id 清單），
  收尾用 `orch/b1118/post.py 頁…`（finish → fix_dups → fix_heads → 套用頁眉頁碼旗標 → 其餘旗標加進 exclude_ids）；
  有 flags.json 的頁不再用理由欄關鍵字排除。`orch/release_ids.txt` 是只因大寫漏調符被寫成 uncertain 的舊標籤（47 行），
  `train_round.py` 把它們放回訓練。
- `train_round.py N 現役模型`：`build_dataset.py --page-crops --from-recognized --extra-labels labels/claude_labels.json`，
  只收合法音節的行，再 `ketos train -i 現役模型 … -r 0.0003 --augment --lag 5 --min-epochs 3`（其餘同第三階段）；
  r4 起加 `--lr 0.0001`（0.0003 在第 2 個 epoch 後 val 下滑）。
- `gate.py 新模型 rN --procs 4`：閘門，在影子目錄重辨識評估頁，不動正式 `recognized/`。測試集 beam 與貪婪 CER
  都不得比現役差（至少一項嚴格變好），端到端創世記 1–20、馬太、馬可、約翰逐節 CER 都不得變差。
- `rerec.py 模型 頁單 行程數 rN`：採用後重辨識；`source=="claude"` 的頁永遠不覆寫。CUDA 初始化失敗（見下）會自動重試。
- `write_drafts.py --books nt`：每卷 `assemble.py --chapters 1-N --write --overwrite-draft`，之後 `build_all.py`。
- `qc_make.py`／`qc_score.py`：品質抽查。隨機抽 10 個修改，另派子代理在不知道哪個是原稿的情況下看圖判斷 A／B 哪個對。

成本與節奏：每兩頁約 30 萬 token、約 20 分鐘；同時跑 4–6 個子代理，一小時 20–26 頁。
2026-11-18 同時跑 10 個：每兩頁約 24 萬 token、約 20 分鐘，weekly 用量每小時約 7.8 個百分點（約 92 萬 token／點），
一小時約 60 頁。2026-11-25 用 20 個並行（Claude Code 同時子代理上限 20），約每小時 15 個 weekly 百分點、一小時約 100 頁。

校正品質量測（2026-11-25，測試頁 0017–0022、453 行、Opus 看不到正本）：同一頁獨立校 3 次，讀法一致 98%，一致的行對照印刷約錯 <1%（多是行尾被裁）；
兩次校對不一致約 1.1–1.5%。所以逐章確認可只請人看「兩次不一致＋uncertain＋clipped」的行。腳本與資料在工作目錄 `eval1125/`（`score.py`、`adjudicate/`）。偶爾有子代理被 API 安全機制誤判中止（"safeguards flagged this message"），先看 result.json 是否已寫完再決定重派。
盲測抽查（每小時抽 10 個修改，另一個子代理不知道哪個是原稿）累計 90 題：80 修對、3 修壞、4 兩者皆錯、3 無法判斷。
2026-10-28 一天的數字記在 `docs/status-history.md`，逐輪細節在工作目錄的 `ROUNDS.md`。

續訓結果（每輪都要過閘門）：

| 模型 | Claude 頁 | 測試集 greedy／beam | 創世記 1–20 | 馬太 | 馬可 | 約翰 | |
|---|---|---|---|---|---|---|---|
| pages3 | — | 1.05%／0.83% | 1.10% | 1.77% | 1.32% | 1.05% | 起點 |
| r1 | 48 | 0.82%／0.66% | 1.03% | 1.72% | 1.30% | 0.91% | 採用 |
| r2 | 102 | 0.63%／0.51% | 0.96% | 1.62% | 1.21% | 1.03% | 採用 |
| r3 | 156 | 0.63%／0.51% | 0.97% | 1.62% | 1.13% | 0.90% | 否決：測試集持平 |
| r4 第 3 epoch | 209 | 0.56%／0.47% | 0.94% | 1.58% | 1.28% | 0.78% | 閘門否決（馬可），使用者決定採用 |
| r4（重新量） | 209 | 0.45%／0.38% | 0.75% | 1.31% | 0.73% | 0.77% | 測試標籤修正、新行框後的基準 |
| r5 第 2 epoch | 309 | 0.42%／0.34% | 0.34% | 1.26% | 0.68% | 0.72% | 採用（現役） |

端到端是逐節 CER，各輪在當時的 recognized 上比較。r3 用 lr 0.0003，第 2 個 epoch 後 val 就一路下滑；r4 改 lr 0.0001。
r4 的馬可差距全在 16:1 一節（兩個模型都讀成一串雜字，編輯數 10 → 13），其餘全面變好，存成
`models/hinghua_r4e3_candidate.mlmodel`，使用者看過後決定採用（`hinghua_r4_best.mlmodel`）。
「r4（重新量）」一列是 2026-11 修正三頁測試標籤（0017 缺兩行、0019 節號錯位、0022 缺字）並換上新行框
（`fill_line_gaps` 切分、跨行框）後，用 r4 重跑的基準，r5 跟它比。r5 用修正後的正本標籤、新行框、
309 頁子代理標籤，lr 0.0001，第 2 個 epoch 最好（val 99.87%）。創世記從 0.75% 降到 0.34%，
幾乎全來自 2:20 一節：r4 沒讀到節號，整節併進 2:19，r5 讀到了。扣掉 2:19–20 兩節，兩者是 0.34% 對 0.33%。
端到端評估頁都在訓練集裡，所以這幾欄看的是有沒有退步，不能當成未見頁面的準確率；未見頁面只看測試集。

節號印錯或磨損、會干擾切節的行，只在 `recognized/<page>.json` 把 `text` 改成序列上的節號，
印法留在 `printed_text`（`errata_by` 註明），不進訓練。看起來像錯字的字母（像 b 的 h、像 u 的 n）是字形受損，
`text` 與 `result.json` 都寫本意、進訓練（見「校對正本」的規則第 1 題）。Google 圖書浮水印與孤立頁碼殘字標成 footer。

子代理常見的錯與因應：

- 「下圓點掉進下一行框頂」、「下一行的調符伸進來像本行的下圓點」：主因不是留白太少，而是行框整個往上偏，
  已由 `recenter_lines` 修正（見「行框垂直偏移」）。留白維持 8 px，不要加大。
- 行框切錯（一框兩行、整行沒有框）時，子代理只能抄到框裡那一行。已知：1221（058、083）、1445（080、084）一框兩行，
  1298（使徒行傳 4 章，055 與 056 之間整行沒有框）、1388（加拉太書，055–077 切割失敗、漏行）、
  0902（以賽亞書 56:1 放大首字的第二行沒有框，子代理讀約為「náng da̤u̍h siû go?ng-dō̤ héng-」）。這幾處草稿缺字，要人工對圖補。
- 小字節號的 3／8、1／7、0／6：子代理比 kraken 好，但磨損處仍會依前後節號推斷；這類行不進訓練。
- 大寫字母沒印調符是常態（下一行的 g 圈、下點常落在大寫字母上方，看起來像調符）：提示要子代理照印、不寫 uncertain；
  r5 草稿常替大寫補上調符，這是新頁最大宗的修改。頁眉（書名與章節）照印全大寫。
- 調符印到大寫母音後面的 n 上（O̤ńg、E̤ńg、An̍g、In̍g、Ṳn̂g）：2026-11-26 起照印、進訓練，主代理不再移動（見「校對正本」規則 5）；提示已加這條、章首小型大寫寫全大寫（規則 6）、連字號的痕跡原則（規則 1）。Du̍a（調符印在 u 上）仍由主代理判斷。
- 子代理回報行框框到兩行、偏上偏下、基線被切時，主代理把那行加進 exclude_ids（flags 不一定有標）。

## Golden 頁：人工逐行確認的測試頁

量 Opus 校正有多準、模型在沒看過的頁上有多準，需要人工逐行確認過的頁（golden）。11-25 的量測（三次 Opus 一致的行約 1% 不符印刷）
有四個弱點：裁判也是 Opus、只有創世記連續 6 頁、樣本小（444 行錯 4 行，95% 區間 0.25%–2.3%）、比對前抹掉了大寫調符與行首尾節號。

**閘門測試集本身的雜訊**：0017–0022 的測試標籤（人工正本對齊而來）與三次 Opus 一致讀法不同的有 65 行（14%），
其中行首尾節號 17、大寫調符 12；r5 與測試標籤「不同」的 67 行裡，50 行 r5 跟三次 Opus 一樣。拿 Opus 一致讀法當答案，r5 整行錯 5%、CER 0.17%，
閘門量到的錯大半是標籤雜訊。`orch/golden/consensus_eval.py` 用 Opus 一致讀法比較模型（較乾淨，但答案仍未經人工確認）。
重跑 `make_labels` 帶進正本修正、欄線修正、章首大寫後，r5 在新測試標籤上 beam 0.34% → 0.18%、整行 90.1% → 95.0%（同一個模型，只換標籤）。

**印刷狀況**：`orch/golden/page_quality.py`（只用 CPU）算每頁筆畫粗細（墨點數／骨架長）與碎片數。Opus 校正過的 700 頁上，
r5 的逐頁 CER 跟筆畫粗細相關（最粗五分之一 0.59%、最細 0.31%）、跟碎片數相關（最多五分之一 0.67%）。0017–0022 屬於「細而斷」，
墨重的頁（箴言、小先知書）測試集完全沒有。樣張 `orch/golden/print_quality_samples.png`；沒有任何標籤的頁 651 頁（`unlabeled_pages.json`）。

**校對網頁**（工作目錄 `orch/golden/`）：

```bash
python3 orch/golden/build_golden.py 0017 0018 …   # → site/img/<頁>_c<欄>.png、site/data/<頁>.json
python3 orch/golden/server.py --port 8765          # 印出網址與 token；結果寫 answers/<頁>_c<欄>.json（每次存檔另記 answers/log.jsonl）
```

一次一欄：左邊整欄圖（不切行），右邊每行一個文字框對齊圖上的行，預填 Opus 多數讀法（照印；章首行已轉大寫），每行可加註解。
焦點所在行在圖上標黃、底部放大鏡顯示該行。按「這欄看完」先存下第一遍結果（`first_pass`），才列出「再看一次」：
三次 Opus 不一致或 r5 不同的行，附各來源讀法。不事先標出疑問行，是為了量「沒給使用者看的行裡藏了多少錯」不偏低。
用時只算畫面可見且 60 秒內有操作的秒數（`first_seconds`、`review_seconds`）。

下一步：0017–0022 做完後，用 golden 取代測試標籤（閘門）、算 Opus 單次與兩次一致的漏看率、r5／r6 的真實 CER；
再依印刷特徵挑 4–6 頁沒有標籤的頁（墨重、細而斷、典型），各讓 Opus 獨立校兩次後做成 golden，這些頁固定不進訓練。

## 行框垂直偏移

鉛字排版的行距固定，但前次切割約 2% 的行基線估錯，行框往上偏 15–60 px：裁圖底邊切過本行的下圓點與逗號，
頂端框進半行上一行（例：0719 第 17 行框裡是完整的第 16 行加上第 17 行的上半）。`common.recenter_lines` 的條件：

- 同欄上下兩行相距 1.85–2.15 個行距，本行比中點高出 0.15 行距以上，就移到中點，上下緣依本頁標準行高重設。
- 只往下移；每欄頭尾兩行不動（沒標成頁眉的頁眉、頁眉下的雙線框、頁碼在那裡，行距本來就不規則）。
- 全本移動 2,591 行（1,109 頁），行數與行序不變。

實測用 r4 **沒訓練過**的 98 頁 Claude 校正頁（Claude 的文字當答案）。訓練頁不能用：模型記得舊裁圖，舊框會佔便宜。

| r4 在這 98 頁上 | 舊框 | 新框 |
|---|---|---|
| 被移動的 215 行 CER／整行全對 | 5.14%／59% | 0.85%／76% |
| 其中偏 30 px 以上（59 行） | 12.4%／22% | 1.6%／58% |
| 其中偏 15–29 px（156 行） | 2.3%／73% | 0.5%／83% |

試過但不採用的：放寬到 1.7–2.3 個行距（真正偏掉那行的鄰行會被誤移，那些行 2.7% → 3.3%）、也往上移
（沒有變好，偏 30 px 以上的少數幾行還變差）。**加大留白**對正常行有害（r4 是用 8 px 訓練的）：
8 px 0.83%、12 px 1.16%、16 px 1.65%。

端到端（四卷評估頁，兩邊同樣分批重辨識）：創世記 1–20 0.94% → 0.90%，馬太 1.58%、馬可 1.28%、約翰 0.79% 都不變。
注意 `gate.py` 的 base 是正式 `recognized/` 原樣，new 是分 4 批重辨識；建 bigram 時排除的是同一批的頁，
所以同一個模型、同一套框也會差 0.01–0.02 個百分點（馬太 1.57%／1.58%、約翰 0.77%／0.79%）。比較裁圖這類
不換模型的改動時，base 也要用同樣分批重跑（`orch/recenter/gate_noise.py`，結果在 `orch/gate_noise_oldboxes/`；
這次量測的其他腳本與說明也在 `orch/recenter/`）。

採用後重辨識了含移動行、又不是 Claude 校正頁的 850 頁；舊結果在 `recognized/backup_before_recenter_20261029/`。
259 頁 Claude 校正頁上的 699 個移動行沒重看（Claude 當時常從下一條的框頂看到掉下去的點），之後可以用新切條請子代理複查。
下一輪續訓時，`make_labels.py`／`build_dataset.py` 會自動用新框裁圖，因裁圖邊緣而排除訓練的行也可以重新納入。

## 筆電環境

DGX 已移交他人、不保證上線（2026-12-02），平常在筆電（Windows、RTX 4060 8 GB）跑；DGX 上線時才用它。

- 目錄：`D:\projects\hinghua-ocr\` 底下 `repo\`（本 worktree）、`work\`（工作目錄）、`dgx\`（DGX 的 env 腳本、
  pip freeze、同步工具、DGX 上的 Claude 對話紀錄，見其 `README.md`）。網站用的 `main` 是 `D:\projects\hinghua-singging`。
- 建環境：Git Bash 跑 `bash scripts/tools/ocr/setup_env_windows.sh <log>`（可重跑）。conda env `hinghua-ocr`：
  python 3.12、torch 2.9.0+cu126、其餘版本照 `scripts/tools/ocr/requirements-kraken.txt`（與 DGX 相同）；
  coremltools 跟 DGX 一樣用 Linux wheel 的純 Python 部分。env 設好 `HINGHUA_OCR_*` 與 `PYTHONUTF8=1`
  （腳本有些 `open()` 沒指定編碼，Windows 預設 cp950 會讀壞平話字）。`ketos.exe` 在 env 的 `Scripts\`。
- 用法：`conda activate hinghua-ocr`，`cd D:\projects\hinghua-ocr\work`，`python ..\repo\scripts\tools\ocr\decode.py …`。
  `orch/` 的腳本從 `orch/paths.py` 取路徑（環境變數，預設是 DGX 佈局），兩台機器都能跑。
- 工作目錄的資料檔（`dataset/*.txt`、標籤 JSON、strip manifest、辨識結果）寫著絕對路徑。換機器先跑
  `python scripts/tools/ocr/rebase_paths.py --to laptop`（同步回 DGX 前 `--to dgx`）；約 10 分鐘，只動 .json .jsonl .txt .tsv。
- DGX 的 `dataset/pages_*/` 是指向 `pagecrops/` 的 symlink，筆電上是實體副本；對照表在 `dgx\symlinks_dataset.tsv`。
- 驗證（2026-12-02）：r5 測試集 516 行 greedy CER 0.27%／整行 91.9%、beam 0.18%／95.0%，與 DGX 完全相同（beam 22 ms/行，
  DGX 8 ms）；0017 頁重辨識 89 行一字不差。`ketos train`（`train_round.py` 的參數，B16、`--augment`、4 workers）
  約 2.0 it/s（DGX 2.7），r7 大小的訓練清單一個 epoch 估約 57 分鐘；GPU 用 5 GB、RAM 約 6 GB（8 個 worker 行程）。
  `-f path` 要行圖旁有 `.gt.txt`：`dataset/pages_*` 有，`pagecrops/` 沒有（測試清單只給 decode.py 用）。
- 記憶體只有 32 GB 且常被瀏覽器吃掉：長工作用獨立行程跑（PowerShell `Start-Process … -WindowStyle Hidden`），
  輸出寫檔，腳本要能重跑接續；訓練吃緊時 `--workers 2`。

## DGX 環境

2026-10-28 起 OCR 在 DGX Spark 上跑（實驗室路徑 `~/projects/` 換成 `~/siniong/projects/`），2026-12-02 起 DGX 移交他人：

- `source ~/siniong/projects/env.sh`：啟用 venv `hinghua-ocr-env`（python 3.12、torch 2.9.0+cu130、kraken 6.0.3、
  albumentations 2.0.8——`ketos --augment` 需要，`pip freeze` 存在 `~/siniong/projects/hinghua-ocr-env-freeze-20261028.txt`），
  設好 `HINGHUA_OCR_*` 與 `$R`（OCR 腳本目錄），並 cd 到 `hinghua-ocr-work/`。沒有 PaddleOCR，舊式 `make_labels.py`
  （不帶 `--from-recognized`）不能用；沒有 openpyxl，`build_all.py` 會略過 `rhyme_table`（只讀 Excel，不影響其他產物）。
- GPU 與他人共用，不要殺別人的行程。統一記憶體：同時啟動多個 kraken 行程常在 CUDA 初始化時 OOM，啟動要錯開
  （`rerec.py` 會自動重試）。全本 1,473 頁 8 個行程約 45 分鐘；重辨識 1,300 頁約 30 分鐘；訓練每個 epoch 9–11 分鐘
  （2.2–2.9 萬行）；閘門約 6 分鐘。
- 長工作一律 `setsid nohup … > log 2>&1 < /dev/null &`；`recognize.py` 的 stdout 是區塊緩衝，看輸出檔 mtime 判斷進度。
- kraken 的去彎曲在訓練的 DataLoader 裡沒有補白邊重試，遇到壞圖整個訓練崩潰（1378_033）；
  `orch/scan_dewarp.py` 先掃出這種圖，列進 `orch/dewarp_bad.txt` 排除。
- DGX 沒有 git 身分與 GitHub 憑證：commit 用 `git -c user.name=… -c user.email=…`，不推。
  筆電拉取：`git remote add dgx ssh://dgx_spark/home/ciaadmin/siniong/projects/hinghua-singging && git fetch dgx ocr-pipeline`。

## 欄線偵測

`common.column_rule` 先找「長垂直黑段」（`long_vertical_ink` 最大值 ≥ 300），找不到就退回一維墨量輪廓。
淡虛線欄線斷得太碎時長垂直段是 0，退回的輪廓常落在左欄文字右緣：左欄行尾被裁、殘字進右欄行首（全書 83 頁走退回分支）。

退回分支另算「細黑點」輪廓（`thin_rule_profile`：每個直欄數左右各 4–12 px 都是白的黑點，9 px 平滑；
虛線整頁在同一個 x，文字的細筆畫散開）。峰值 ≥ 800、≥ 次高峰 2 倍、且與一維結果差 > 8 px 才改用它，
只改到真正偏掉的 10 頁：0059 0063 0091 0650 0684 0698 0699 0716 1171 1225（commit 33619eb）。
這 10 頁已用 r5 重辨識（舊 JSON 在工作目錄 `recognized/backup_before_colrule_20261118/`），
四頁 Claude 頁（0684 0698 0699 0716）重切條、子代理重看，舊標籤與整頁排除已移除。

沒有可見欄線的頁，一維輪廓有時停在左欄文字右緣（或右欄行首），一側是文字、另一側才是欄溝的白帶。
`_snap_to_gutter` 檢查結果兩側：只有一側有白隙時改取附近最寬白帶（≥ 30 px）的中心；真的欄線兩側都白，不動。
改到 6 頁經文頁：0016 0021 0023 0044 0079 0103（各移 26–41 px），已用 r5 重辨識（舊 JSON 在 `recognized/backup_before_colsnap_20261126/`），
找回行尾的標點與短詞。0016、0023 的人工正本標籤與測試頁 0021 的測試行圖都是舊裁法裁的，下次重建資料集才會更新。

長垂直段分支本身也不完美：粗實線略斜時取的是平均位置，0031、0085 的左欄行尾在部分高度被裁（子代理回報，已排除那幾行）。
可能的改法是左欄框右緣放寬到欄線傾斜範圍（`erase_rule` 本來就會塗白 ±12 px），未試。

## 已知限制

- 行框來自 `buc_ocr` 專案的切割，只在本地修補（合併碎片、補漏行）；若要整頁重切，需重跑該專案的 `batch_segmentation.py`。
- 改了 `page_lines` 之後，`recognized/<page>.json` 的行數會跟新裁法對不上，`make_labels.py --from-recognized`
  會略過那些頁並提示，要先重跑 `recognize.py`。
- 章首放大字母幾乎都要人工修。
- 原書沒有段落小標，`###` 由人工另加。
