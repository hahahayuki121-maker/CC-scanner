# CC Scanner v10.0 Beta.1 — 部署及驗收

**研究／模擬專用。沒有下單程式、沒有真實持倉讀取、沒有槓桿交易。TradingView逐根核對尚未完成。**

## 安裝（main）

1. 先備份現有 `scanner.py`、`.github/workflows/scanner.yml`。舊 Scanner 保持停用；不要同時跑舊版、新版。既有 v0.5 週末研究工作流程可保留手動執行。
2. 根目錄放入 `scanner.py`、`test_scanner_beta.py`、`cc_watchlist.json`、`cc_beta_state.json`。本包的 `cc_weekend_research.py` 和 `test_weekend_research.py` 與 v0.5 原版完全相同，若現有版本一致，不需覆蓋；若不同，應使用本包凍結的 v0.5。**狀態 JSON 只在首次安裝時上傳，日後升級不可覆蓋。**
3. `.github/workflows/scanner.yml` 用本包同名檔替換。使用既有 Secrets：`ALPACA_KEY`、`ALPACA_SECRET`、`TG_TOKEN`、`TG_CHAT_ID`。不把任何 secrets 填入程式或 repo。
4. Actions → `CC Scanner v10.0 Beta (paper only)` → Run workflow，`mode=scan`，`new_symbols` 留空。舊 workflow 若仍是 disabled，先手動 Enable workflow；自動排程預設仍被變數閘門關閉。
5. 檢查執行日誌、資料覆蓋、TG 訊息與狀態提交是否成功。GitHub Actions 的 GITHUB_TOKEN 需允許寫入 main（workflow `contents: write`）；若分支保護或組織規則阻擋，請勿移除重要保護以硬闖，先停止部署並調整狀態保存架構。前次 connector 寫入失敗與 Actions 權限不是同一件事。
6. 手動驗收成功後，到 repo Settings → Secrets and variables → Actions → Variables → New repository variable，名稱 `CC_BETA_ENABLED`，值 `true`。設成 `false` 可停用排程；正在執行的工作不會因此被取消。手動工作仍可執行。

## 公開 repository 注意

此版本將股池、模擬狀態、模型成交價格、通知 outbox、審查及摘要保存到 Git main。**公開 repo 的這些檔案及其 Git 歷史均可被外界看到**，包括新增股代號。不要填真實持倉、資產、交易所保證金、私密文章或個人資料。無原始行情存檔；但衍生數據的保存／公開仍須符合資料商條款。若不願公開，先改用合適的私人儲存方案，或不要啟用此版本。此程式未建立私人儲存、也未代為更改 repo 權限。切換私人 repo 可能改變 Actions 額度。

## 使用方式

- `scan`：手動掃描；美股以延遲 SIP 15m closed bars 建立 1H/4H/D/W，另有 Kraken ETH/BTC、BTC/USD 現貨觀察。
- `review`：輸入逗號分隔的最多 10 個新 US 股票，新增永久股池，重跑個股審查。首次安裝已匯入 v0.5 的 PAYS、NET、SAIL、FFIV、OKTA、ZETA、FROG、MANH、SHOP、AMZN；匯入時間不是文章推薦時間。新股全是觀察，無自動交易升級。最多額外 60 股。
- `history`：手動更新最近 30/90 日固定池歷史重播與報告，使用同一批行情；非全新樣本外。
- `weekly`：直接發送已存的紙上週報與最近歷史重播，不下載行情。

排程（UTC cron 以 GitHub 實際執行為準）：每小時 :50；另有平日 13–15 UTC :05、20/21 UTC :20。美股只在交易日 08:55–17:00 ET 執行；DST/假日以交易所行事曆判斷。隔夜加密監控與美股獨立。週六台灣 09–11 點第一個成功工作發送週報，預期約 09:50；週末前最後完整交易日收盤掃描重用行情產生 30/90 日歷史重播，漏跑時可用 history 補。紙上績效 7/30/90/365 日；歷史重播與紙上績效分開。每次美股掃描仍重取 320 日 15m 行情（批次分頁、節流），不是持久增量快取；請觀察實際 API 次數及耗時。無全市場搜尋。

## 模型邊界

- 固定 41 股中 27 檔為五輪研究核心（US），其中 S1/S2 多頭為模擬候選；其餘符合資料條件者僅觀察。00662（台股）、ANT/SPCX/AGLT（身分）、WOLF（重整）暫不接入；BTC 獨立監控。ASX/TSM 在此使用美國上市代號，不是台股 3711/2330。固定清單不會自行淘汰。
- 三個相互獨立的 $5000 模擬組合，VWAP_BASE、VWAP_MTF、GUARDED_BASE，均使用 1H SAR 觀測後出場；S1/S2；每筆風險 0.25% 或高波動 0.15%，每組最多兩個持倉、每日兩筆。同類風險、淨RR、開盤區間及VWAP重新核對。單邊模型成本5bps；未包含真實價差、借券、停牌成交序列或市場沖擊。新股依波動率／成交金額分類後，以 2 或 2.5 RR 做描述性回測，風險預算仍沿用研究版 0.15%；不是自動交易資格。分類使用研究視窗資訊，非嚴格事前分類。
- 延遲 SIP：截止使用執行時間減16分鐘後取整15m。只用已收盤K線。首次不補做舊交易；觀測後 +2 分鐘緩衝再安排未來15m bar 模擬進場，原訊號超過60分鐘、跨交易日、價格超出範圍則拒絕。成交是日後讀到的該 bar 開盤價，非市場真實成交；狀態存檔／Git 提交與通知仍可能再有延遲。SAR 出場按實際觀測後未來K線，硬停損是預先假設存在的紙上停損模型，跳空用開盤價。資料缺漏或歷史價格修訂時凍結模擬部位，不虛構成交。無實盤保護單。
- 盤前 09:05 附近可能只有 08:45 ET 快照，09:00 快照至少延後約16分鐘可見；開盤首15m亦受資料延遲。無完整隔夜行情、無即時報價、無歷史新聞事件鎖。15m 異常量價、S3–S6 等僅觀察；完整 S7 實際持倉修復及 S8 未實作。午夜至07:00台灣例行TG訊息設定無聲（通知可能仍出現）。
- ETH/BTC、BTC/USD 只使用 Kraken 現貨公開 OHLC，多週期與 .038/.05 關卡（ETH/BTC）。交易所資料源可能不通，標示 UNKNOWN；不是用戶永續合約，無半木夏或 BREAK 交易推薦，無強平推算。
- 交易 ledger 從啟用日起算，不匯入舊版假交易或已實現績效。Telegram 先存 outbox 再發送，成功後存確認；失敗下次重試；網路逾時／程序中止或 Git push 衝突可能造成重複訊息，ID 可核對，非 exactly-once。凍結部位需要人工核對；尚無自動解凍工具。
- 320 日暖機較 v0.5 的 1000 日短，訊號可能有差異；相同策略函式不等於全部線上流程與歷史回測完全一致。TV parity、跨標的真正樣本外、完整宏觀新聞與合約模型未完成。1 年/3–5年歷史研究仍手動 v0.5；每週完整重跑並非必要。

## 測試

`python -m unittest -q test_scanner_beta test_weekend_research`（76 項）；`python smoke_beta.py`（合成資料，4 股320天）。測試不連實際 Alpaca／Kraken／TG，不能保證 GitHub 環境正常。`test_results.txt` 是本次本地執行輸出。
