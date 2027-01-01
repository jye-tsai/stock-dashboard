// 成本停損(scripts/stops.mjs)
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { costStop, applyStops } from '../scripts/stops.mjs';
import { alertText } from '../scripts/alerts.mjs';
const { mergeServerFields } = createRequire(import.meta.url)('../scripts/calc.js');
const cfg = { enabled: true, pct: 10, by_code: {}, off: [] };
assert.equal(costStop({ code: '00878', cost: 28.26 }, 10), 25.44);      // ETF <50:0.01,往上取
assert.equal(costStop({ code: '0050', cost: 90.87 }, 10), 81.8);        // ETF ≥50:0.05
assert.equal(costStop({ code: '2330', cost: 1707.96 }, 10), 1540);      // 個股 ≥1000:5
assert.equal(costStop({ code: '0050', cost: 100 }, 10), 90);            // 整除不多跳一檔
assert.equal(costStop({ code: '0050', cost: 0 }, 10), 0);
const d = { holdings: [
  { code: '2330', cost: 1707.96, lots: 2.33, stop: 1600 }, { code: '0050', cost: 90.87, lots: 2, stop: 70 },
  { code: '00878', cost: 28.26, lots: 6, stop: 0 }, { code: '00919', cost: 0, lots: 0, stop: 20 }] };
assert.deepEqual(applyStops(d, cfg).map(c => [c.code, c.from, c.to]), [['0050', 70, 81.8], ['00878', 0, 25.44]]);
assert.equal(d.holdings[0].stop, 1600); assert.equal(d.holdings[0].stopAuto, undefined);   // 自己設較緊 → 保留
assert.equal(d.holdings[3].stop, 20);                                                      // 沒持股 → 自己設的不動
assert.deepEqual(applyStops(d, cfg), []);                                                  // 同一天重跑不變
d.holdings[2].cost = 27.5; assert.deepEqual(applyStops(d, cfg).map(c => c.to), [24.75]);   // 往下攤平 → 跟著降
d.holdings[2].stop = 26; applyStops(d, cfg); assert.equal(d.holdings[2].stop, 26);         // 之後自己調緊 → 保留
d.holdings[1].lots = 0; applyStops(d, cfg); assert.equal(d.holdings[1].stop, 0); assert.equal('stopAuto' in d.holdings[1], false);   // 賣光清掉
assert.deepEqual(applyStops({ holdings: [{ code: '0050', cost: 90, lots: 1 }] }, { ...cfg, off: ['0050'] }), []);
assert.equal(applyStops({ holdings: [{ code: '0050', cost: 100, lots: 1 }] }, { ...cfg, by_code: { '0050': 15 } })[0].to, 85);
// 網頁儲存時合併:Action 新算的停損帶進來,自己改過的不蓋
const remote = { priceUpdated: '2027-01-04 13:40', holdings: [{ code: 'A', cost: 10, stop: 9, stopAuto: 9 }, { code: 'B', cost: 10, stop: 9, stopAuto: 9 }] };
const local = { priceUpdated: '2027-01-04 10:00', holdings: [{ code: 'A', cost: 10, stop: 0 }, { code: 'B', cost: 10, stop: 9.5 }] };
mergeServerFields(local, remote); assert.deepEqual(local.holdings.map(h => h.stop), [9, 9.5]);
assert.match(alertText([{ kind: 'stop', h: { code: '0050', price: 81, stop: 81.8, stopAuto: 81.8 } }], '2027-01-04 10:00'), /照持股成本自動算/);
console.log('stops.test: 成本停損通過');
