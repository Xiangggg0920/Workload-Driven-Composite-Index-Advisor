# Workload-Driven Composite Index Advisor

## 1. 專案介紹

這個專題從 SQL 工作負載與 PostgreSQL 統計資料產生複合索引建議，再實際測量不同索引配置的查詢時間、Buffers 和儲存空間。

| 階段 | 完成內容 |
| --- | --- |
| Week 1 | 建立 TPC-H 資料生成、Schema 與 PostgreSQL 匯入流程 |
| Week 2 | 實作 SQL 解析、候選索引、成本估算與預算選擇 |
| Week 3 | 比較 Baseline、Single-column、Suboptimal、Advisor，完成四輪測量與圖表 |

正式實驗使用 TPC-H SF1 的 orders／lineitem 和[二十條 SQL](workload/benchmark20.sql)。GitHub 的 `week2-week3` 分支已附上 **4 策略 × 3 預算 × 4 輪**的成果，48 組皆完成，包含 1,920 次暖機與 4,800 次正式測量。

組員 Clone 後可以直接看 CSV 和圖表來分析、寫報告，**不用先重跑原環境約 2.5 小時的 Benchmark**：

- [分析與圖表](benchmark/results/3c-four-rounds-2beee5cb9384/analysis/)：先看 `aggregates.csv`、`analysis.json` 與 PNG／PDF；逐查詢資料在 `queries.csv`，每次測量在 `attempts.csv`。
- [原始測量與計畫](benchmark/results/3c-four-rounds-2beee5cb9384/run/)：保留時間、Buffers、完整 Query Plan、索引配置與容量。

想自行重現時，再照第 2～5 節執行；只想用既有資料重畫圖，可直接看第 6 節。

### 專案架構

| 資料夾 | 主要用途 |
| --- | --- |
| `dataset/` | 產生 TPC-H 資料、匯入 PostgreSQL，並檢查資料完整性 |
| `workload/` | Smoke 與正式 SQL、查詢驗證及覆蓋說明 |
| `advisor/` | 解析 SQL，依儲存預算推薦複合索引 |
| `strategy_benchmark/` | 規劃四策略實驗、管理實驗索引與中斷復原 |
| `benchmark/` | 透過 EXPLAIN 測量查詢，保存時間、Buffers 與 Query Plan |
| `analysis/` | 整理實驗結果、產生 CSV 與圖表，以及索引預算分析 |
| `tests/` | 自動化測試與回歸測試 |
| `report/` | Proposal、研究設計與階段成果紀錄 |

## 2. 環境與安裝

只看第 1 節的既有成果時，開啟 CSV 或圖表即可。要自行重測，準備 Windows PowerShell 5.1／7、Python 3.11 x64（含 `py` 啟動器）及本機 PostgreSQL 17。資料庫帳號要能建庫並讀取伺服器資訊，範例使用 `postgres`。

SF1 建置使用 UTF8／libc locale、未開啟 WAL archiving 或 replication slots 的本機環境。專案與 PostgreSQL 資料所在磁碟各預留 20 GiB，後續驗證與實驗至少要有 10 GiB 可用。首次安裝套件及 DuckDB TPC-H 擴充套件需要網路。

~~~powershell
$repoUrl = Read-Host '貼上本專案的 GitHub Clone URL'
git clone --branch week2-week3 $repoUrl Workload-Driven-Composite-Index-Advisor
Set-Location .\Workload-Driven-Composite-Index-Advisor
~~~

## 3. 資料準備

在專案根目錄執行。第一次會建立 `.venv`、安裝套件，若缺少 `.env` 就從範本建立。填好 `.env` 的主機、連接埠、帳號與密碼後，再執行一次。既有 `PG*` 環境變數優先於 `.env`。

~~~powershell
.\setup.ps1
~~~

新環境輸入 `SETUP` 後，腳本先準備 `advisor_smoke`（SF0.01），再建立 `advisor_benchmark`（SF1）、匯入並驗收。SF0.01 用於現行建置的測試與比對。驗收檔預設存於 `benchmark/results/setup/acceptance.json`。

已有驗收通過的 SF1 時，可直接沿用。若驗收檔在其他位置，傳入 `-Acceptance`；若本機已有資料庫但檢查沒通過，先查看錯誤和原有資料。腳本會保留既有資料庫與檔案。

~~~powershell
.\setup.ps1 -Acceptance 'benchmark/results/sf1-3a-integrity.json'
~~~

上面的路徑是既有驗收檔的例子，請換成自己的檔案。只想離線分析可用 `.\setup.ps1 -PythonOnly` 安裝套件。

## 4. 執行 Advisor

資料準備完成後，可單獨查看推薦。`--budget-mb` 的單位是 MiB，輸出為推薦與索引容量估算。

~~~powershell
.\.venv\Scripts\python.exe -B -m advisor --workload workload/benchmark20.sql --dsn 'dbname=advisor_benchmark' --budget-mb 100
~~~

## 5. 執行 Benchmark

Week 3 依 **3A → 3B → 3C** 執行：

- **3A 資料準備與驗收**。第 3 節建立 SF1 並檢查完整性。
- **3B 索引預算規劃**。估算 100、500、1024 MiB 的索引配置。
- **3C 正式效能實驗**。比較四策略並分析測量結果。

~~~powershell
.\run_experiment.ps1
# 自訂單輪的測量設定
.\run_experiment.ps1 -Rounds 1 -Warmup 0 -Repeats 3
# 先看計畫與 dry-run
.\run_experiment.ps1 -PlanOnly
~~~

預設四輪、每條 SQL 暖機 2 次、測量 5 次，共 48 組。可以用 `-NoLiveProgress` 關閉同視窗進度。若要沿用第 3 節以外的驗收檔，執行實驗時也加上 `-Acceptance <檔案>`；已有同一份資料統計的預算報告時，可加 `-Budgets <檔案>` 跳過重算。資料或統計改變後，改用相符的驗收檔或重新規劃。

腳本會印出 plan 的 SHA-256 與索引預覽位置。看完 plan 和 dry-run，再輸入 `RUN` 核准，程式會以該 SHA 驗證計畫。正式測量會在 `advisor_benchmark` 建立及清理實驗索引，請選沒有其他查詢的時段。超出實際容量預算的配置會回滾並記錄。

每次輸出到 `benchmark/results/experiment_日期_時間_r輪數_w暖機_m測量_識別碼/`。例如 `experiment_2026-11-28_143015_r4_w2_m5_ab12cd34`，即使參數相同也會使用新目錄。`review/` 是計畫與 DDL 預覽，`run/` 是測量資料，`analysis/` 是分析與圖表。測量檔例如 `round-01_0100MiB_baseline_r01b100s1.json`，保留原本的單元編號。

### 中斷後清理

按一次 Ctrl+C，等程式退出。如果還有索引需要清理，將 `$runDir` 換成該次實驗的 `run/` 目錄並先預覽：

~~~powershell
$runDir = Read-Host '貼上該次實驗的 run 目錄'
.\.venv\Scripts\python.exe -B -m strategy_benchmark recover --run-dir $runDir
~~~

預覽列出本次留下的索引時，先備份 journal，再核准清理。復原只處理索引，重測會另開一批。

~~~powershell
$runId = (Get-Content "$runDir/plan.json" -Raw -Encoding UTF8 | ConvertFrom-Json).run_id
Copy-Item "$runDir/journal.json" (Join-Path $runDir ('journal.before-recovery.' + [guid]::NewGuid().ToString('N') + '.json'))
.\.venv\Scripts\python.exe -B -m strategy_benchmark recover --run-dir $runDir --execute --approve-run-id $runId
~~~

## 6. 分析與產圖

新實驗完成後會自動畫圖。先看 `experiment-summary.json` 與 `strategy-comparison.csv`，細節在 `query-results.csv`、`measurement-attempts.csv`、`index-capacities.csv`。圖表以 `exp1`、`exp2`、`exp3` 開頭，提供 PNG、SVG、PDF。

第 1 節的四輪成果仍使用原本的 `analysis.json`、`aggregates.csv` 等檔名。如需重畫圖，可以用下列命令讀取舊批次或新批次，輸出到一個新目錄。重新分析只需要 Python 套件。

~~~powershell
$runDir = 'benchmark/results/3c-four-rounds-2beee5cb9384/run'
$output = Join-Path 'benchmark/results' ('analysis-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
.\.venv\Scripts\python.exe -B -m analysis.strategy_results --run-dir $runDir --output-dir $output
~~~

## 7. 測試與限制

~~~powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
~~~

PostgreSQL 測試預設略過。這是使用 TPC-H 衍生資料與自訂 SQL 的實驗，研究目標見 [Proposal](report/Group9.pdf)。

- Advisor 可解析 Q01～Q16。Q17～Q20 仍會測量，但不參與推薦。估算容量與實測容量分開記錄。
- 實驗比較整體索引配置，無法單獨判斷欄位順序的影響。Shared Read 表示讀入 PostgreSQL buffer，可能由 OS cache 滿足。
- 跨輪結果與同輪、同預算的 Baseline 配對。四輪平衡策略順序，但時間仍可能漂移。容量與效能圖反映本次受測的配置。
