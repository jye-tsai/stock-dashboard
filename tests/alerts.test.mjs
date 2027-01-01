// 停損 / 目標價提醒(scripts/alerts.mjs):跨過去只發一次、回到安全區才重新起算、改價位重算、資料異常不發、賣光清狀態
import assert from 'node:assert/strict';
import { scanAlerts, alertText, scheduleGap, scheduleGapAlert } from '../scripts/alerts.mjs';

const H = (price, o = {}) => ({ code: '2330', name: '台積電', lots: 2, cost: 1850, prevClose: 2475, stop: 2400, target: 3000, price, ...o });
const data = { holdings: [H(2475)] };
const step = (price, o, want, wantState) => {
  data.holdings[0] = H(price, o);
  const fire = scanAlerts(data, '2026-09-25 13:35');
  assert.deepEqual(fire.map(f => f.kind), want, `price ${price} ${JSON.stringify(o)}`);
  assert.deepEqual(Object.keys(data.alerts), wantState, `state after ${price}`);
  return fire;
};

step(2475, {}, [], []);                                          // 正常
const fired = step(2395, {}, ['stop'], ['2330:stop']);           // 跌破停損 → 發
step(2380, {}, [], ['2330:stop']);                               // 還在下面 → 不重發
step(2410, {}, [], ['2330:stop']);                               // 回到停損 ~ +1% 之間 → 不重算
step(2380, {}, [], ['2330:stop']);                               // 又跌下去 → 不重發
step(2430, {}, [], []);                                          // 回到 +1% 以上 → 重算
step(2390, {}, ['stop'], ['2330:stop']);                         // 再跌破 → 重發
step(2390, { stop: 2395 }, ['stop'], ['2330:stop']);             // 改了停損價 → 重算後重發
step(3010, { prevClose: 2900, stop: 2395 }, ['target'], ['2330:target']);   // 達目標
step(3500, { prevClose: 2900, stop: 2395 }, [], ['2330:target']);           // 漲超過 10.5%(超出漲跌停)→ 資料異常不發
step(3010, { prevClose: 2900, lots: 0, stop: 2395 }, [], []);              // 賣光 → 清狀態
step(3010, { prevClose: 2900, stop: 0, target: 0 }, [], []);               // 沒設價位 → 不檢查

// 兩檔同時觸發,訊息分段
const two = { holdings: [H(2395), H(3010, { code: '0050', name: '元大台灣50', prevClose: 2900 })] };
const f2 = scanAlerts(two, '2026-09-25 13:35');
assert.deepEqual(f2.map(f => f.kind + ':' + f.h.code), ['stop:2330', 'target:0050']);
const txt = alertText(f2, '2026-09-25 13:35');
assert.match(txt, /^⚠ 停損提醒 13:35\n2330 台積電 現價 2,395 ≤ 停損 2,400\n今日 -3\.2%｜成本 1,850\(\+29\.5%\)\n停損是你自己設的/);
assert.match(txt, /🎯 目標價提醒 13:35\n0050 元大台灣50 現價 3,010 ≥ 目標 3,000\n今日 \+3\.8%｜成本 1,850\(\+62\.7%\)\n目標價是你自己設的/);

// 單檔的文字(跟 update-prices 實際送 LINE 的一樣)
assert.equal(alertText(fired, '2026-09-25 13:35').split('\n').length, 4);
console.log('alerts.test: 15 個情境通過');

// ─── 排程斷線偵測
const G = (prev, now) => scheduleGap(prev, now);
assert.equal(G('2026-10-02 10:00', '2026-10-02 10:20'), null);                         // 正常 10 分一班
assert.deepEqual(G('2026-10-02 10:14', '2026-10-02 10:45'), { gap: 31, last: '10:14' }); // 同一天斷 31 分
assert.equal(G('2026-10-01 13:50', '2026-10-02 09:20'), null);                         // 早上第一筆前,還在寬限內
assert.deepEqual(G('2026-10-01 13:50', '2026-10-02 10:02'), { gap: 62, last: '2026-10-01 13:50' }); // 今天(10/02)的實況
assert.equal(G('2026-10-01 13:50', '2026-10-02 15:08'), null);                         // 盤後不喊
assert.equal(G('2026-10-02 09:00', '2026-10-03 11:00'), null);                         // 週六不喊
const gd = { alerts: { 'sched:2026-10-01': {}, '2330:stop': {} } };
assert.match(scheduleGapAlert(gd, '2026-10-01 13:50', '2026-10-02 10:02', 'workflow_dispatch'), /^⚠ 股價排程可能停了 10:02\n上次更新 2026-10-01 13:50,中間 62 分鐘/);
assert.deepEqual(Object.keys(gd.alerts).sort(), ['2330:stop', 'sched:2026-10-02']);   // 舊日期清掉、停損狀態不動
assert.equal(scheduleGapAlert(gd, '2026-10-02 10:02', '2026-10-02 10:50', 'schedule'), '');  // 同一天只喊一次
console.log('alerts.test: 排程斷線 9 個情境通過');

// ─── 大盤反彈追蹤盤中提醒(indexAlerts / probAt)
{
  const { indexAlerts, probAt } = await import('../scripts/alerts.mjs');
  const kd = { k: 15.6, d: 20.3, zone: [39546, 40991], near_line: 38755,
    next: { type: 'golden', close: 36510, low: true },
    prob: { floor: 34848, rv: 59, rows: [{ name: '滿足區下緣', target: 39546 }, { name: '滿足區上緣', target: 40991 }] } };
  const d = { alerts: {} };
  const p = probAt(36867, kd.prob);
  assert.equal(p.length, 2); assert.ok(p[0].p20[1] > p[1].p20[1]); assert.equal(p[0].first, 45);
  assert.equal(indexAlerts(d, kd, '2026/12/16', 36700, '2026-12-17 10:30'), '');            // 12:00 前不做 KD 試算
  let t = indexAlerts(d, kd, '2026/12/16', 36700, '2026-12-17 12:05');
  assert.match(t, /③低檔黃金交叉/); assert.match(t, /滿足區下緣 39,546:20日內/);
  assert.equal(indexAlerts(d, kd, '2026/12/16', 36800, '2026-12-17 12:15'), '');            // 同一天不重發
  t = indexAlerts(d, kd, '2026/12/16', 39600, '2026-12-17 13:00');
  assert.match(t, /已進滿足區/); assert.doesNotMatch(t, /接近滿足區/);
  assert.match(indexAlerts(d, kd, '2026/12/16', 34800, '2026-12-17 13:10'), /跌破近 60 日最低 34,848/);
  assert.equal(indexAlerts({ alerts: {} }, kd, '2026/12/17', 39600, '2026-12-17 13:00'), '');   // 盤後已更新成今天的 kd → 不用
  const d2 = { alerts: { 'ix:2026-12-16:zone': {} } };
  indexAlerts(d2, kd, '2026/12/16', 36000, '2026-12-17 09:30');
  assert.deepEqual(Object.keys(d2.alerts), []);                                              // 舊日期狀態清掉
  const kd2 = { ...kd, buy_zone: [35500, 36500] }, d3 = { alerts: {} };
  assert.match(indexAlerts(d3, kd2, '2026/12/17', 36400, '2026-12-18 10:00'), /跌進回檔買回區 35,500～36,500/);
  assert.equal(indexAlerts(d3, kd2, '2026/12/17', 36300, '2026-12-18 10:10'), '');
  assert.match(indexAlerts(d3, kd2, '2026/12/17', 35400, '2026-12-18 10:20'), /跌破回檔買回區下緣/);
  const d4 = { alerts: {}, holdings: [{ code: '0050', watch: true, price: 88, prevClose: 90 }, { code: '2330', lots: 2, price: 2000 }] };
  const t4 = indexAlerts(d4, kd2, '2026/12/17', 36400, '2026-12-18 10:00');
  assert.match(t4, /觀察:0050 88\(-2\.22%\)/); assert.doesNotMatch(t4, /2330/);        // 觀察清單只帶 watch:true
  const codec = (await import('node:module')).createRequire(import.meta.url)('../scripts/codec.js');
  const plan = await codec.decode(JSON.parse((await import('node:fs')).readFileSync(new URL('../chips/entry_plan.json', import.meta.url), 'utf8')));   // 混淆格式:順便驗證解得開
  plan.paused = false; plan.enabled = true; plan.batches.forEach((b, i) => { b.done = false; delete b.target; b.budget = [{ '00878': 700000, '0050': 400000 }, { '00878': 750000, '0050': 600000 }][i]; });   // 預算固定,不跟著使用者改計畫變
  const kd5 = { ...kd, buy_zone: [36700, 37200] }, hs = [{ code: '00878', watch: true, price: 27.2 }, { code: '0050', watch: true, price: 87 }];
  const d5 = { alerts: {}, holdings: hs };
  assert.doesNotMatch(indexAlerts(d5, kd5, '2026/12/22', 37300, '2026-12-23 10:00', plan), /第 1 批/);
  const t5 = indexAlerts(d5, kd5, '2026/12/22', 37150, '2026-12-23 10:10', plan);
  assert.match(t5, /第 1 批到價/); assert.match(t5, /00878 買 26 張 × 27.2 元/); assert.match(t5, /0050 買 5 張 × 87 元/); assert.match(t5, /合計約 114.2 萬/); assert.doesNotMatch(t5, /第 2 批/);
  assert.equal(indexAlerts(d5, kd5, '2026/12/22', 37100, '2026-12-23 10:20', plan), '');                    // 同日不重發
  assert.match(indexAlerts(d5, kd5, '2026/12/22', 35450, '2026-12-23 10:30', plan), /第 2 批到價/);
  assert.doesNotMatch(indexAlerts({ alerts: {}, holdings: hs }, kd5, '2026/12/22', 34800, '2026-12-23 10:30', plan), /批到價/);   // 跌破先停
  plan.batches[0].target = { '00878': 21, '0050': 4 };                                                     // 分批買:只列還差的張數,買齊就不發
  const held = (a, b) => ({ alerts: {}, holdings: [{ code: '00878', lots: a, price: 27.2 }, { code: '0050', lots: b, price: 87 }] });
  const t6 = indexAlerts(held(9, 4), kd5, '2026/12/22', 37150, '2026-12-23 10:10', plan);
  assert.match(t6, /00878 買 12 張/); assert.doesNotMatch(t6, /0050 買/); assert.match(t6, /合計約 32.6 萬/);
  assert.doesNotMatch(indexAlerts(held(21, 4), kd5, '2026/12/22', 37150, '2026-12-23 10:10', plan), /第 1 批到價/);
  plan.batches[0].done = true;
  assert.doesNotMatch(indexAlerts({ alerts: {}, holdings: hs }, kd5, '2026/12/22', 37000, '2026-12-23 10:30', plan), /第 1 批到價/);
  console.log('alerts.test: 大盤反彈追蹤 + 進場計畫 21 個情境通過');
}

// ─── 每週分批買提醒(weeklyAlert)
{
  const { weeklyAlert } = await import('../scripts/alerts.mjs');
  const plan = { enabled: true, stop: 34848, batches: [{ n: 1, target: { '00878': 8, '0050': 3 } }], weekly: { orders: [{ date: '2027-01-05', '00878': 1, '0050': 0 }, { date: '2027-01-12', '00878': 1, '0050': 1 }] } };
  const mk = (a = 6) => ({ holdings: [{ code: '00878', lots: a, price: 28 }, { code: '0050', lots: 2, price: 90 }] }), lj = { kd: { buy_zone: [36700, 37200] }, derisk: { active: false } };
  const d = mk(), r = weeklyAlert(d, plan, lj, 38800, '2027-01-05 12:50');
  assert.match(r.text, /^🛒 今天的分批買 12:50\n00878 買 1 張 × 28 ≈ 2\.8 萬\n合計約 2\.8 萬/);
  assert.equal(weeklyAlert(d, plan, lj, 38800, '2027-01-05 13:00'), null);                       // 一天一次
  assert.equal(weeklyAlert(mk(), plan, lj, 38800, '2027-01-05 12:45'), null);                     // 還沒到
  assert.equal(weeklyAlert(mk(), plan, lj, 38800, '2027-01-06 12:55'), null);                     // 不是買單日
  assert.equal(weeklyAlert(mk(7), plan, lj, 38800, '2027-01-05 12:50'), null);                    // 已買
  assert.match(weeklyAlert(mk(), plan, lj, 38800, '2027-01-12 12:50').text, /00878 買 2 張[^]*0050 買 1 張/);   // 漏買併入
  assert.match(weeklyAlert(mk(), plan, { ...lj, derisk: { active: true } }, 38800, '2027-01-05 12:50').text, /先不要買/);
  assert.match(weeklyAlert(mk(), plan, lj, 34800, '2027-01-05 12:50').text, /停買線/);
  assert.equal(weeklyAlert(mk(), plan, lj, 37100, '2027-01-05 12:50'), null);                     // 已到第 1 批價位 → planOrders 發
  console.log('alerts.test: 每週分批買 9 個情境通過');
}
