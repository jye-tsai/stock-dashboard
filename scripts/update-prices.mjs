// 在 GitHub Action 的伺服器端執行:抓台股「即時價」→ 寫回 data.json(v2 格式,編解碼在 scripts/codec.js)。
// 即時來源:Yahoo(regularMarketPrice)優先 → 證交所 MIS(z/pz)補。
// 時間戳:只要這次有抓到即時價,就更新 priceUpdated 與該檔 priceTime(就算價格沒變),
//         所以「時間有沒有前進」可用來判斷即時更新是否真的在運作。
// 防還原:只有即時價能覆蓋現有價格;收盤價(OpenAPI)只用來初始化「完全沒有價格」的新標的。
import fs from 'node:fs';
import { createRequire } from 'node:module';
// 與前端共用的損益計算模組(scripts/calc.js,UMD):改費率 / 稅率只改那一份,history 的 un / ret 才會跟畫面一致
const PfCalc = createRequire(import.meta.url)('./calc.js');
// 與前端共用的 data.json 編解碼(scripts/codec.js,UMD):v2 格式、確定性加密,沒變的 history 列 byte 相同,git 才有 delta
const PfCodec = createRequire(import.meta.url)('./codec.js');
import { scanAlerts, alertText, scheduleGapAlert, indexAlerts, weeklyAlert } from './alerts.mjs';   // 停損 / 目標價 / 排程斷線判斷(純函式,tests/alerts.test.mjs 直接測)
import { applyStops } from './stops.mjs';                                         // 成本停損:盤後算好寫回 holdings[].stop(tests/stops.test.mjs)
import { misQuote, misQuery, mergeLive } from './quote.mjs';                 // 即時價取捨:MIS 優先、Yahoo(延遲約 20 分)補(tests/quote.test.mjs)

const FILE = process.env.DATA_FILE || 'data.json';
const PUBLIC_LOG = !!process.env.GITHUB_ACTIONS;   // repo 公開,執行紀錄別人看得到 → 張數 / 成本 / 市值 / 停損價都不印

// 讀:明文 / v1(整包一行密文)/ v2 都吃;寫:一律 v2(舊檔跑一次就自動升格)
async function readData() { return PfCodec.decode(JSON.parse(fs.readFileSync(FILE, 'utf8'))); }
async function writeData(data) { fs.writeFileSync(FILE, PfCodec.stringify(await PfCodec.encode(data))); }

// 台北時間戳(直接 UTC+8 手算,不依賴 runner 時區資料庫;台灣無日光節約,固定 +8),例:2026-06-15 12:16
function taipeiStamp() {
  const d = new Date(Date.now() + 8 * 3600 * 1000);
  const z = n => String(n).padStart(2, '0');
  return `${d.getUTCFullYear()}-${z(d.getUTCMonth() + 1)}-${z(d.getUTCDate())} ${z(d.getUTCHours())}:${z(d.getUTCMinutes())}`;
}

// 逾時 / 429 / 5xx / 連線錯誤 → 間隔 800ms 重試一次;其他 4xx(如 404 = 該後綴不存在)不重試
async function fetchJson(url, ms = 12000, retry = 1) {
  for (let attempt = 0; ; attempt++) {
    try {
      const r = await fetch(url, {
        signal: AbortSignal.timeout(ms),
        headers: { 'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json' }
      });
      if (!r.ok) { const e = new Error('HTTP ' + r.status); e.retryable = r.status === 429 || r.status >= 500; throw e; }
      return await r.json();
    } catch (e) {
      const retryable = e.retryable || e.name === 'TimeoutError' || e.name === 'AbortError' || !!e.cause;
      if (attempt >= retry || !retryable) throw e;
      await new Promise(res => setTimeout(res, 800));
    }
  }
}

// epoch 秒 → 台北日期 'YYYY-MM-DD';判斷來源的「最後成交日」是否為今日(平日休市時 Yahoo / MIS 仍回上一交易日的價)
function tpeDate(epochSec) {
  if (!(epochSec > 0)) return '';
  return new Date(epochSec * 1000 + 8 * 3600 * 1000).toISOString().slice(0, 10);
}

// Yahoo chart 回傳的日 K 棒中,日期(台北)早於 today 的最後一根非空 close → { date, close };沒有 → null
// (Yahoo 對台股 ETF 常有某天 close = null,所以要回日期,讓呼叫端跟自家 history 比誰新)
function prevCloseFromBars(r, today) {
  const ts = r && r.timestamp, cl = r && r.indicators && r.indicators.quote && r.indicators.quote[0] && r.indicators.quote[0].close;
  if (!ts || !cl) return null;
  let best = null;
  for (let i = 0; i < ts.length; i++) { const d = tpeDate(ts[i]); if (d && d < today && cl[i] > 0) best = { date: d, close: Math.round(cl[i] * 100) / 100 }; }
  return best;
}

// 昨收:自家 history(今天之前最後一天有該檔價 = 當日 14:00 結算存的收盤)與 Yahoo 日 K 比日期,取較新者;同日以 Yahoo 為準
// 兩邊都沒有 → meta.previousClose(台股盤中常是 null)→ 0。不用 chartPreviousClose(那是整段 range 之前的收盤)。
function pickPrevClose(histPc, barPc, metaPc) {
  const cands = [histPc, barPc].filter(x => x && x.date && x.close > 0);
  if (!cands.length) return metaPc > 0 ? metaPc : 0;
  cands.sort((a, b) => a.date < b.date ? -1 : a.date > b.date ? 1 : (a === barPc ? 1 : -1));
  return cands[cands.length - 1].close;
}

// 由 history 整理各檔「今天之前最後一天的收盤」→ { code: { date, close } }
function histPrevClose(history, codes, today) {
  const out = {};
  (history || []).forEach(h => {
    if (!h || !h.date || h.date >= today || !h.prices) return;
    codes.forEach(c => { const p = h.prices[c]; if (p > 0 && (!out[c] || h.date > out[c].date)) out[c] = { date: h.date, close: p }; });
  });
  return out;
}

// 即時來源 2(補 MIS):Yahoo 財經(regularMarketPrice;台股約延遲 20 分鐘)。昨收 / 除息 / 上市櫃後綴也從這裡拿
// - 各檔並行查;後綴先用上次記住的(symHint:上市 .TW / 上櫃 .TWO),沒有才依序試
// - 只接受 regularMarketTime 落在今日(台北)的價:平日休市 Yahoo 仍回上一交易日收盤,不能當即時價
// 回傳 { live: {code: price}, sym: {code: suffix}, exDiv: {code: {date, amount}} }
async function fromYahoo(codes, prev, today, symHint = {}, histPc = {}) {
  const live = {}, sym = {}, exDiv = {};
  const one = async c => {
    const sufs = symHint[c] ? [symHint[c], ...['.TW', '.TWO'].filter(s => s !== symHint[c])] : ['.TW', '.TWO'];
    for (const suf of sufs) {
      try {
        const j = await fetchJson(`https://query1.finance.yahoo.com/v8/finance/chart/${c}${suf}?interval=1d&range=5d&events=div`);   // events=div:順便拿除息資料
        const m = j?.chart?.result?.[0]?.meta;
        const p = m?.regularMarketPrice;
        if (!(p > 0)) continue;
        const tradeDay = tpeDate(m.regularMarketTime);
        if (tradeDay !== today) { console.log(`${c}${suf}: Yahoo 最後成交日 ${tradeDay || '?'} 非今日,不視為即時價`); return; }
        live[c] = p; sym[c] = suf;
        // 今日除息:events.dividends 的 date 是台北今天 → 記 exDiv,前端算今日損益會把昨收扣掉股息(除息價差不算虧損)
        const divs = j?.chart?.result?.[0]?.events?.dividends || {};
        for (const k of Object.keys(divs)) { const dv = divs[k]; if (tpeDate(dv.date) === today && dv.amount > 0) exDiv[c] = { date: today, amount: dv.amount }; }
        // 昨收 → 前端算今日漲跌%(見 pickPrevClose;曾因用 chartPreviousClose 把今日損益算成一週累計)
        const pc = pickPrevClose(histPc[c], prevCloseFromBars(j.chart.result[0], today), m.previousClose);
        if (prev && pc > 0) prev[c] = pc;
        return;
      } catch (e) { console.log(`${c}${suf}: ${e.message}`); }
    }
  };
  await Promise.all(codes.map(one));
  return { live, sym, exDiv };
}

// 即時來源 1(優先):證交所 MIS,真即時。取捨規則在 quote.mjs(09:00 前不收試撮價、收盤集合競價不用 pz)。
// MIS 偶爾回空資料(2026-10-05 09:05 實例)→ 隔 1.5 秒重試一次。回 { live, prev }
async function fromMis(codes, today, hhmm, symHint = {}) {
  const out = { live: {}, prev: {} };
  if (!codes.length || hhmm < 900) return out;
  const url = () => `https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=${misQuery(codes, symHint)}&json=1&delay=0&_=${Date.now()}`;
  for (let attempt = 0; attempt < 2; attempt++) {
    const j = await fetchJson(url(), 15000);
    const why = [], via = {};                      // via:不是用成交價 z 的檔數(pz / bid);why:沒拿到價的原因(資料日 / z / pz),記在 log 方便查 MIS 為何沒給
    for (const s of j.msgArray || []) {
      const q = misQuote(s, today, hhmm);
      if (!q || !(q.price > 0)) why.push(`${s.c} d=${s.d} z=${s.z} pz=${s.pz} b=${String(s.b || '').split('_')[0]}`);
      else if (q.via !== 'z') via[q.via] = (via[q.via] || 0) + 1;
      if (!q) continue;
      if (q.price > 0) out.live[q.code] = q.price;
      if (q.prev > 0) out.prev[q.code] = q.prev;
    }
    const miss = codes.filter(c => !(out.live[c] > 0));
    if (Object.keys(via).length) console.log(`MIS 沒有成交價 z,改用:${Object.entries(via).map(([k, n]) => `${k} ${n} 檔`).join('、')}`);
    if (miss.length) console.log(`MIS 第 ${attempt + 1} 次:回 ${(j.msgArray || []).length} 筆,沒價 ${miss.join('、')}${why.length ? `(${why.join(';')})` : ''}`);
    if (!miss.length || attempt === 1) break;
    await new Promise(r => setTimeout(r, 1500));   // 有缺就隔 1.5 秒再查一次(只補缺的,已拿到的保留)
  }
  return out;
}

// 股票池 stocks.json(持股表單的代號智能查詢用):證交所 + 櫃買 OpenAPI 全部上市 / 上櫃個股與 ETF 的 [代號, 名稱, 市場]。
// 公開資料、明碼、約 60 KB;一天只換一次(14:00 那班;沒檔就馬上補)。來源異常筆數太少就不覆寫,寧可舊也不要空。
const STOCKS_FILE = process.env.STOCKS_FILE || 'stocks.json';
async function refreshStockPool(today, hh) {
  let cur = null;
  try { cur = JSON.parse(fs.readFileSync(STOCKS_FILE, 'utf8')); } catch (e) { /* 沒檔 → 下面直接補 */ }
  if (cur && cur.updated === today) return;
  if (cur && hh < 14) return;
  const out = [];
  try {
    const tw = await fetchJson('https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL', 30000);
    for (const r of tw || []) if (r.Code && r.Name) out.push([String(r.Code).trim(), String(r.Name).trim(), 'TW']);
  } catch (e) { console.log(`股票池 上市 失敗:${e.message}`); }
  try {
    const otc = await fetchJson('https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes', 30000);
    for (const r of otc || []) if (r.SecuritiesCompanyCode && r.CompanyName) out.push([String(r.SecuritiesCompanyCode).trim(), String(r.CompanyName).trim(), 'OTC']);
  } catch (e) { console.log(`股票池 上櫃 失敗:${e.message}`); }
  if (out.length < 1000) { console.log(`股票池 只有 ${out.length} 筆,疑似來源異常,不覆寫`); return; }
  out.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);
  fs.writeFileSync(STOCKS_FILE, JSON.stringify({ updated: today, list: out }));
  console.log(`股票池 stocks.json:${out.length} 檔(上市 ${out.filter(x => x[2] === 'TW').length} / 上櫃 ${out.filter(x => x[2] === 'OTC').length})`);
}

// 加權指數(TAIEX)當前點位 → 供前端「對比大盤」
// 先抓證交所 MIS(tse_t00,即時);沒有才用 Yahoo ^TWII(延遲約 20 分,2026-10-07 09:00/09:05 都還是前一天收盤)
async function fromTaiex(today, hhmm) {
  try {
    if (hhmm >= 900) {
      const j = await fetchJson(`https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=tse_t00.tw&json=1&delay=0&_=${Date.now()}`, 15000);
      const q = misQuote((j.msgArray || [])[0], today, hhmm);
      if (q && q.price > 0) return { value: q.price, src: 'MIS' };
    }
  } catch (e) { console.log(`加權指數 MIS 失敗(${e.message}),改用 Yahoo`); }
  return { value: await fromTaiexYahoo(), src: 'Yahoo' };
}
async function fromTaiexYahoo() {
  try {
    const j = await fetchJson('https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?interval=1d&range=1d');
    const m = j && j.chart && j.chart.result && j.chart.result[0] && j.chart.result[0].meta;
    const p = m && m.regularMarketPrice;
    return p > 0 ? p : 0;
  } catch (e) { return 0; }
}

// 某 Yahoo symbol 的歷史日收盤(回補用);回傳 { 'YYYY-MM-DD': close }
async function fetchYahooDailyClose(symbol) {
  const map = {};
  try {
    const j = await fetchJson(`https://query1.finance.yahoo.com/v8/finance/chart/${symbol}?interval=1d&range=6mo`);
    const r = j && j.chart && j.chart.result && j.chart.result[0];
    const ts = r && r.timestamp;
    const cl = r && r.indicators && r.indicators.quote && r.indicators.quote[0] && r.indicators.quote[0].close;
    if (ts && cl) {
      const z = n => String(n).padStart(2, '0');
      for (let i = 0; i < ts.length; i++) {
        const c = cl[i];
        if (!(c > 0)) continue;
        const d = new Date(ts[i] * 1000 + 8 * 3600 * 1000);   // 轉台北日期
        map[`${d.getUTCFullYear()}-${z(d.getUTCMonth() + 1)}-${z(d.getUTCDate())}`] = Math.round(c * 100) / 100;
      }
    }
  } catch (e) {}
  return map;
}

// 收盤價(只用來初始化「完全沒有價格」的新標的)
async function fromTwse() {
  const list = await fetchJson('https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL', 20000);
  const map = {};
  (list || []).forEach(s => { const p = parseFloat(s.ClosingPrice); if (p > 0) map[s.Code] = p; });
  return map;
}
async function fromTpex() {
  const list = await fetchJson('https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes', 20000);
  const map = {};
  (list || []).forEach(s => {
    const code = s.SecuritiesCompanyCode || s.Code || s.code;
    const p = parseFloat(s.Close || s.ClosingPrice || s.close);
    if (code && p > 0) map[code] = p;
  });
  return map;
}

// ─── LINE 推播:判斷在 alerts.mjs,這裡只負責送出。回傳是否送達(沒 secrets / 失敗 → false)
async function pushLine(text) {
  console.log('提醒:' + (PUBLIC_LOG ? text.split('\n')[0] + '(內容不印)' : '\n' + text));
  const tok = process.env.LINE_CHANNEL_TOKEN, uid = process.env.LINE_USER_ID;
  if (!tok || !uid) { console.log('沒有 LINE secrets,提醒只寫 log'); return false; }
  if (process.env.LINE_RETRY) { console.log('push 衝突重跑輪:上一輪已送過,不重送'); return true; }
  try {   // 免費額度每月 200 則:本月已用 ≥180 → 提醒先停,留給盤前 / 盤後推播(跟 chips/scripts/common.py LINE_SOFT_LIMIT 一致)
    const used = (await (await fetch('https://api.line.me/v2/bot/message/quota/consumption', { headers: { Authorization: 'Bearer ' + tok } })).json()).totalUsage;
    if (used >= 180) { console.log(`LINE 本月已用 ${used} 則,超過 180,提醒只寫 log`); return true; }
  } catch (e) { console.log('查 LINE 用量失敗(照常發):', e.message); }
  try {
    const r = await fetch('https://api.line.me/v2/bot/message/push', {
      method: 'POST', headers: { Authorization: 'Bearer ' + tok, 'Content-Type': 'application/json' },
      body: JSON.stringify({ to: uid, messages: [{ type: 'text', text: text.slice(0, 4900) }] }),
    });
    console.log('LINE 提醒:', r.status);
    return r.ok;
  } catch (e) { console.log('LINE 提醒失敗:', e.message); return false; }
}

// 停損 / 目標價盤中提醒:沒送出去 → 不記狀態,下一輪再試
async function sendAlerts(data, fire, stamp) {
  if (!fire.length) return;
  if (!await pushLine(alertText(fire, stamp))) fire.forEach(f => delete data.alerts[f.key]);
}

async function main() {
  // 週末不動作(台北星期六/日);排程設成每天跑,由這裡擋掉非交易日,避免漏掉週五又不在假日亂寫
  const tpeDow = new Date(Date.now() + 8 * 3600 * 1000).getUTCDay(); // 0=日 .. 6=六(台北)
  if (tpeDow === 0 || tpeDow === 6) { console.log('週末(台北),不更新'); return; }

  const data = await readData();
  const holdings = data.holdings || [];
  const codes = [...new Set(holdings.map(h => h.code).filter(Boolean))];
  if (!codes.length) { console.log('沒有可查詢的代號,結束。'); return; }

  const stamp = taipeiStamp();
  const today = stamp.slice(0, 10);
  console.log(`時間 ${stamp}`);
  try { await refreshStockPool(today, +stamp.slice(11, 13)); } catch (e) { console.log(`股票池 失敗:${e.message}`); }   // 與市價無關,失敗不影響後面

  // 即時價:MIS 優先(真即時),Yahoo 補(延遲約 20 分;昨收 / 除息 / 後綴都靠它,所以照跑)
  // 兩個來源都只接受「最後成交日 = 今日」的價,平日休市(國定假日)不會把昨日收盤當即時價寫進 history
  const prevClose = {}, yahooSym = {}, exDivs = {};
  const symHint = {};
  holdings.forEach(h => { if (h.code && h.yahooSym) symHint[h.code] = h.yahooSym; });
  let yLive = {};
  try {
    const y = await fromYahoo(codes, prevClose, today, symHint, histPrevClose(data.history, codes, today));
    yLive = y.live; Object.assign(yahooSym, y.sym); Object.assign(exDivs, y.exDiv || {});
    if (Object.keys(exDivs).length) console.log('今日除息:', Object.entries(exDivs).map(([c, d]) => `${c} ${d.amount}`).join('、'));
  } catch (e) { console.log(`Yahoo 失敗(${e.message})`); }
  let mis = { live: {}, prev: {} };
  try { mis = await fromMis(codes, today, +stamp.slice(11, 13) * 100 + +stamp.slice(14, 16), { ...symHint, ...yahooSym }); }
  catch (e) { console.log(`MIS 失敗(${e.message})`); }
  for (const c in mis.prev) if (!(prevClose[c] > 0)) prevClose[c] = mis.prev[c];   // 昨收以 Yahoo(含除息判斷)為準,MIS 只補缺
  const { live, src } = mergeLive(mis.live, yLive);
  const nMis = Object.values(src).filter(x => x === 'MIS').length, nY = Object.values(src).filter(x => x === 'Yahoo').length;
  console.log(`即時價: MIS ${nMis} 檔、Yahoo(延遲約 20 分) ${nY} 檔,共 ${Object.keys(live).length}/${codes.length}`);

  // 只有「完全沒有價格、即時也沒抓到」的新標的,才用收盤價初始化
  let eod = {};
  const needInit = holdings.filter(h => h.code && !(h.price > 0) && !(live[h.code] > 0)).map(h => h.code);
  if (needInit.length) {
    try { eod = await fromTwse(); } catch (e) { console.log(`證交所收盤 失敗(${e.message})`); }
    if (needInit.some(c => !(eod[c] > 0))) {
      try { const t = await fromTpex(); for (const k in t) if (!(eod[k] > 0)) eod[k] = t[k]; } catch (e) {}
    }
  }

  let changed = 0, liveHit = 0;
  for (const h of holdings) {
    if (!h.code) continue;
    if (prevClose[h.code] > 0) h.prevClose = prevClose[h.code];   // 昨收(供前端算今日漲跌%)
    if (yahooSym[h.code]) h.yahooSym = yahooSym[h.code];           // 記住上市/上櫃後綴,下次省一次必失敗的查詢
    if (exDivs[h.code]) h.exDiv = exDivs[h.code];                   // 今日除息(供前端調整昨收)
    else if (h.exDiv && h.exDiv.date !== today) delete h.exDiv;    // 過期的清掉
    if (live[h.code] > 0) {
      liveHit++;
      h.priceTime = stamp;                                   // 最後抓到即時價的時間(有抓到就更新)
      if (h.price !== live[h.code]) { h.price = live[h.code]; changed++; }
    } else if (!(h.price > 0) && eod[h.code] > 0) {
      h.price = eod[h.code]; h.priceTime = stamp; changed++; // 初始化新標的
    }
  }
  const noLive = codes.filter(c => !(live[c] > 0) && !(eod[c] > 0));
  if (noLive.length) console.log('即時抓不到:', noLive.join('、'));

  if (liveHit > 0 || changed > 0) {
    // 排程斷線:上次 priceUpdated 離現在太久 = 主排程漏跑,這次是別的來源補上的 → 一天喊一次(先算,下面就會蓋掉 priceUpdated)
    const gapText = scheduleGapAlert(data, data.priceUpdated, stamp, process.env.GITHUB_EVENT_NAME);
    if (gapText && !await pushLine(gapText)) delete data.alerts['sched:' + today];   // 沒送出去 → 下一輪再試
    data.updated = stamp.slice(0, 10);
    data.priceUpdated = stamp;     // 最後成功抓到即時價的時間 → 判斷是否真的在即時更新

    // 加權指數(對比大盤用);抓不到就不寫,前端會自動略過
    let taiex = 0;
    try { const t = await fromTaiex(today, +stamp.slice(11, 13) * 100 + +stamp.slice(14, 16)); taiex = t.value; if (taiex) console.log(`加權指數: ${taiex}(${t.src})`); } catch (e) {}

    // 記錄每日資產走勢(同一天只留最新一筆,供前端畫淨值曲線)
    const tot = PfCalc.totals(data);     // 與前端同一份計算(scripts/calc.js)
    const day = stamp.slice(0, 10);
    data.history = Array.isArray(data.history) ? data.history : [];
    const entry = { date: day, mv: tot.mv, cost: tot.cost, un: tot.unreal, real: tot.realized, div: tot.dividend, ret: tot.totalReturn };
    if (taiex > 0) entry.taiex = taiex;
    if (taiex > 0) {                                               // 大盤反彈追蹤(KD 交叉價 / 滿足區 / 破底):用前一交易日盤後的 chips/data/latest.json
      try {
        const lj = JSON.parse(fs.readFileSync(process.env.CHIPS_LATEST || 'chips/data/latest.json', 'utf8'));
        let plan = null; try { plan = await PfCodec.decode(JSON.parse(fs.readFileSync('chips/entry_plan.json', 'utf8'))); } catch (e) { console.log('進場計畫讀不到:', e.message); }   // 進場計畫(到價附下單明細);沒檔案就略過
        const txt = indexAlerts(data, lj.kd, lj.date, taiex, stamp, plan);
        if (txt && !await pushLine(txt)) (indexAlerts.lastKeys || []).forEach(k => delete data.alerts[k]);   // 沒送出去 → 下一輪再試
        const wk = weeklyAlert(data, plan, lj, taiex, stamp);                                                // 週二分批買:12:50 起提醒一次
        if (wk && !await pushLine(wk.text)) delete data.alerts[wk.key];
      } catch (e) { console.log('大盤反彈追蹤略過:', e.message); }
    }
    const tsmcH = holdings.find(h => h.code === '2330');          // 台積電當前價(單獨拉出來比)
    if (tsmcH && tsmcH.price > 0) entry.tsmc = tsmcH.price;
    entry.prices = {};                                             // 各檔當日價(前端持股表 sparkline 用)
    for (const h of holdings) if (h.code && h.price > 0) entry.prices[h.code] = h.price;
    entry.lots = {};                                               // 各檔當日張數(15:40 推播比對前一交易日 → 今日進出)
    entry.costs = {};                                              // 各檔當日均價(加碼時推回買進價)
    for (const h of holdings) if (h.code) { entry.lots[h.code] = +h.lots || 0; if (h.cost > 0) entry.costs[h.code] = h.cost; }
    const last = data.history[data.history.length - 1];
    if (last && last.date === day) data.history[data.history.length - 1] = entry;
    else data.history.push(entry);
    if (data.history.length > 400) data.history = data.history.slice(-400);

    // 回補:history 裡還沒有 taiex / tsmc 的舊日期,用歷史日收盤補齊(一次抓,自我修復)
    // 補不到的(Yahoo 該日無 bar、或超出 6 個月範圍)標 *Miss,之後不再為它重抓;今日那筆不標(盤中還會補)
    const needFill = data.history.some(h => (!(h.taiex > 0) && !h.taiexMiss) || (!(h.tsmc > 0) && !h.tsmcMiss));
    if (needFill) {
      const [th, sh] = await Promise.all([fetchYahooDailyClose('%5ETWII'), fetchYahooDailyClose('2330.TW')]);
      const thOk = Object.keys(th).length > 0, shOk = Object.keys(sh).length > 0;   // 來源整個掛掉時不亂標 miss
      let f1 = 0, f2 = 0, miss = 0;
      for (const h of data.history) {
        if (!(h.taiex > 0)) {
          if (th[h.date] > 0) { h.taiex = th[h.date]; delete h.taiexMiss; f1++; }
          else if (thOk && h.date !== day && !h.taiexMiss) { h.taiexMiss = 1; miss++; }
        }
        if (!(h.tsmc > 0)) {
          if (sh[h.date] > 0) { h.tsmc = sh[h.date]; delete h.tsmcMiss; f2++; }
          else if (shOk && h.date !== day && !h.tsmcMiss) { h.tsmcMiss = 1; miss++; }
        }
      }
      if (f1 || f2 || miss) console.log(`回補 大盤 ${f1} 天、台積電 ${f2} 天;標記補不到 ${miss} 項`);
    }

    // 回補各檔歷史日收盤 → history[].prices[code](sparkline 用):只補近 90 筆,一檔一次 Yahoo 6 個月日線;
    // 補不到的日期標 pricesMiss[code],之後不再為它重抓;今日那筆不標(盤中會再寫)
    const RECENT = data.history.slice(-90);
    for (const c of codes) {
      const need = RECENT.some(h => h.date !== day && !(h.prices && h.prices[c] > 0) && !(h.pricesMiss && h.pricesMiss[c]));
      if (!need) continue;
      const closes = await fetchYahooDailyClose(c + (yahooSym[c] || symHint[c] || '.TW'));
      const ok = Object.keys(closes).length > 0;                   // 來源掛掉時不亂標 miss
      let f = 0, m = 0;
      for (const h of RECENT) {
        if (h.date === day || (h.prices && h.prices[c] > 0) || (h.pricesMiss && h.pricesMiss[c])) continue;
        if (closes[h.date] > 0) { h.prices = h.prices || {}; h.prices[c] = closes[h.date]; f++; }
        else if (ok) { h.pricesMiss = h.pricesMiss || {}; h.pricesMiss[c] = 1; m++; }
      }
      if (f || m) console.log(`回補 ${c} 歷史價 ${f} 天;補不到 ${m} 天`);
    }

    if (stamp.slice(11, 16) >= '13:30') {                            // 收盤後:照持股成本重算停損價(設定 chips/stop_loss.json;失敗不影響股價更新)
      try {
        const ch = applyStops(data, JSON.parse(fs.readFileSync('chips/stop_loss.json', 'utf8')));
        if (ch.length) console.log('成本停損更新:', PUBLIC_LOG ? `${ch.length} 檔` : ch.map(c => `${c.code} ${c.from || '無'} → ${c.to}`).join('、'));
      } catch (e) { console.log('成本停損略過:', e.message); }
    }

    await sendAlerts(data, scanAlerts(data, stamp), stamp);   // 停損 / 目標價提醒(價格都更新完才檢查)

    await writeData(data);
    console.log(`寫回:即時 ${liveHit} 檔、價格變動 ${changed} 檔${PUBLIC_LOG ? '' : `;總市值 ${tot.mv}、總報酬 ${tot.totalReturn}`}(${stamp})`);
  } else {
    console.log('沒有「今日」的即時價(休市日或即時來源不通),維持原狀不寫檔;時間戳不前進');
  }
}

main().catch(e => { console.error('執行失敗:', e); process.exit(1); });
// end
