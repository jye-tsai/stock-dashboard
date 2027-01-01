// 成本停損(使用者 2027-01-01 要求每天盤後算、寫回 data.json)。純函式,update-prices.mjs 13:30 後呼叫;設定在 chips/stop_loss.json
// 停損價 = 成本 × (1 − pct%),往上取到可掛單的價位。h.stopAuto 記上次自動算的值,用來分辨哪些是使用者自己改的:
//   自己設的比自動算的高(較緊)→ 保留;較低或沒設 → 換成自動算的。張數 0 → 只清掉自動設的,自己設的不動。
const tick = (p, etf) => etf ? (p < 50 ? 0.01 : 0.05) : p < 10 ? 0.01 : p < 50 ? 0.05 : p < 100 ? 0.1 : p < 500 ? 0.5 : p < 1000 ? 1 : 5;
export function costStop(h, pct) {
  if (!(h.cost > 0) || !(pct > 0 && pct < 100)) return 0;
  const raw = h.cost * (1 - pct / 100), t = tick(raw, /^00/.test(h.code));
  return Math.round(Math.ceil(raw / t - 1e-6) * t * 100) / 100;
}
export function applyStops(data, cfg) {
  const out = [];
  if (!cfg || !cfg.enabled) return out;
  for (const h of data.holdings || []) {
    if (!h.code || (cfg.off || []).includes(h.code)) continue;
    const old = +h.stop || 0, mine = old > 0 && old !== h.stopAuto;
    if (!(h.lots > 0)) { if (h.stopAuto !== undefined) { if (!mine) h.stop = 0; delete h.stopAuto; } continue; }
    const v = costStop(h, (cfg.by_code || {})[h.code] ?? cfg.pct);
    if (!(v > 0) || (mine && old > v)) continue;
    if (old !== v) out.push({ code: h.code, from: old, to: v });
    h.stop = v; h.stopAuto = v;
  }
  return out;
}
