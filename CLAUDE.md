# 給 Claude 的固定指示(每次對話自動讀到)

你沒有跨對話記憶。這份檔就是記憶:使用者的習慣、固定流程、別踩的雷都寫在這裡。專案全貌看 `README.md`(先讀「快速定位」那段)。

## 使用者說「看盤前 / 看盤後 / 今天怎樣」時的固定流程

數據是程式自動抓的,**但裡面沒有任何新聞**(資料來源只有 Yahoo / Stooq / 期交所 / 證交所 / 永豐 PDF,沒有富途、沒有新聞源)。時事要你自己上網查。

1. **先拿最新數據**(雲端 session 是新 clone,先 `git fetch origin main` 再讀 `origin/main` 的版本)
   - 盤前:`chips/data/premarket_YYYYMMDD_claude.txt`(或 `premarket_latest.json`)。週日中午那班會標成「下週一」。
   - 盤後:`chips/data/YYYYMMDD_claude.txt`(或 `latest.json`)。融資約 21:30 後才補。
   - 庫存:`node tools/show-data.mjs`(data.json 是 v2 混淆格式:市價明文、其餘加密;這支會解開印重點;不寫檔)。
   - **先檢查日期**:檔案日期不是今天(盤前:今天或下週一)就直說「資料還沒更新到今天」,不要拿舊資料當今天講。
2. **照檔案開頭「【給 Claude】」那段的指示上網查時事**:盤前查前一交易日收盤後到現在(美股、費半、輝達 / 台積電 ADR、利率、美元台幣、油金、地緣政治、今日將公布的數據);盤後查今天台股、外資、半導體、匯率、盤後公告。整理 3–5 則,每則附來源與時間。
3. **合併說明**:時事 + 數據對照(哪些數字可能跟哪則消息有關),再帶到使用者的持股(今日損益、今日進出)。
4. **規矩**:查不到 / 不能上網就直說,不要猜;檔案寫「⚠ 需手動補 / 【缺】」的欄位,請使用者上傳截圖補,不要自己補數字;最後提醒不是投資建議。

## 排程與觸發(出事先看這裡)

- 盤中股價:Cloudflare cron `:00/:10…` + cron-job.org `:05/:15…`(兩路並行),網頁超過 15 分沒更新會補觸發。
- 盤前兩路錯開:cron-job.org 06:40 早班 + Cloudflare 07:20 備援;週日 12:00 先發週一盤前。盤後 15:30 / 15:40 / 15:45。LINE 同一天只發一次。早班 07:00 前缺夜盤或美股主指就不發 LINE、不記已發(`panghu.premarket_early_hold`),留給 07:20 那班;所以 LINE 時間是 06:4x 還是 07:2x 可以看出早班有沒有抓齊。
- 休市日盤前整班跳過(`chips/scripts/market_calendar.py`):週末、`chips/closed_days.json` 手動清單、證交所休市日表、臺北市全天停止上班(颱風假)。判斷依據存在 `chips/data/market_calendar.json`;程式漏判時請使用者在 `closed_days.json` 加一行。盤後遇休市會自動退回前一交易日、同日不重發,不用另外處理。
- 連假後的盤前:美股 / ADR / 債匯漲跌自動改成「台股前收以來 N 個美股交易日累計」並列逐日(文字表有 ⚠ 連假那行);夜盤只取緊接在台股前收那天之後的一段,連假後幾晚沒有夜盤會註明「只反映第一天」。期貨 / 外匯取美股收盤那天的價,07:20 的盤中即時價不採用(存在 `live` 欄位)。
- 每個觸發都帶來源(GitHub 執行紀錄標題如「股價 cloudflare」「籌碼 盤後 cronjob」);可靠度報表 `reports/triggers.md`(每週六)。
- 圖卡與永豐轉圖(PNG)只在孤兒分支 `media`(`chips/scripts/push_media.sh` 每班重建、留 30 天),main 與本機 clone 看不到 PNG 是正常的;籌碼站與 LINE 用 raw.githubusercontent.com 的 media 網址。
- 大盤反彈提醒(使用者 2026-11-23 要求,**成立時一定要提醒**):盤後 `fetch_all.kd_live` 抓證交所高低月表算日 KD(9,3,3),結果在當日 json 的 `kd` 與 claude.txt 的「【KD 追蹤】」。門檻在 `chips/kd_alert.json`(滿足區 39,546～40,991、離下緣 2% 內算接近)。①接近滿足區且 K≥80、②高檔死亡交叉、③低檔黃金交叉(昨 K 或 D ≤20、K 上穿 D;2026-12-16 加)→ LINE 盤後訊息最上面加「🔔 反彈提醒」;早班沒算到、後面班次才成立會補發一則短訊。盤後分析時看到「🔔」要在回覆第一句講。目的是使用者想趁反彈把弱勢 ETF 換到強勢 ETF。
- 反彈目標機率表(使用者 2026-12-16 要求**每天追蹤**):同一班算在 `kd.prob`(`kd.rebound_prob`,隨機漫步模型,目標=5 日均 / 20 日均 / 滿足區上下緣 / 近 20 日高,停損參考=近 60 日最低),claude.txt「【反彈目標機率】」、LINE 帶滿足區兩條。盤後回覆要附這張表,並跟前一天比較變化。使用者部位:台積電與 0050 不動,只有 00981A 會依滿足區分批減碼。
- 反彈追蹤盤前 / 盤中也提醒(使用者 2026-12-17 要求):盤後同時存「下一交易日收盤到多少 KD 會交叉」(`kd.next`)。盤前 `premarket.premarket_rebound` 用夜盤價重算交叉差距與滿足區機率 → claude.txt「【反彈追蹤(盤前…)】」、LINE「── 反彈追蹤 ──」;盤中 `scripts/alerts.mjs indexAlerts`(update-prices 每次抓到加權指數時)在 12:00 後達到交叉價、接近 / 進入 / 超過滿足區、跌破近 60 日最低時各發一次 LINE(同日同事件不重發)。盤前分析回覆也要講交叉價與夜盤差距。
- 說書人(LINE / 籌碼站的奇幻・修仙・萬妖劇情)開關:`chips/story.json` 的 world(奇幻 / 修仙 / 萬妖 / 隨機 / 關閉);儀表板冒險主題的說書在 ⚙️ 設定。故事只包裝真實數字,看盤分析仍以數字為準。
- 細節、Cron 清單、出事怎麼查:`cloudflare/README.md`。Worker 正本是 `cloudflare/worker.mjs`,改完要使用者自己貼到 Cloudflare。

## 改程式的規矩

- 測試:`node tests/run.mjs`、`python3 -m unittest discover -s tests -p "test_*.py"`,都要綠燈才 push。
- 改了前端(`app.js` / `charts.js` / `styles.css` / `scripts/calc.js` / `index.html`)→ `node tools/bump.mjs` 換版號,不要手改。
- `data.json` 以 repo 為正本(排程每 5 分鐘在寫),不要拿本機舊檔蓋;真要改資料,先 pull 最新、只動要改的欄位。格式與金鑰只在 `scripts/codec.js`(前端 / Action / show-data 共用)與 `chips/scripts/notify.py`(Python 解碼),改格式兩邊一起改並加版本號,舊格式要繼續讀得開。
- 使用者在手機 / 網頁操作,說明用繁體中文、白話,給可以直接貼上的東西(程式碼整段、設定值逐欄)。
