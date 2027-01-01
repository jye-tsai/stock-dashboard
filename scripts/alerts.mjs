// 停損 / 目標價提醒的判斷(純函式,不碰網路、不讀環境變數);update-prices.mjs 每次更新股價後呼叫,tests/alerts.test.mjs 直接測
// ─── 停損 / 目標價盤中提醒(LINE):價位是自己設的,這裡只負責「碰到了告訴你」
// 同一檔同一種提醒跨過去只發一次;價格回到停損 +1% 以上(目標 −1% 以下)或改了價位才重新起算。
// 狀態存在 data.alerts(跟著 data.json 一起加密);漲跌超過 ±10.5%(超出漲跌停)視為資料異常不發;LINE secrets 沒設就只寫 log。
export function scanAlerts(data, stamp) {
  const st = data.alerts && typeof data.alerts === 'object' ? data.alerts : {};
  const fire = [];
  for (const h of data.holdings || []) {
    if (!h.code) continue;
    const held = h.lots > 0 && h.price > 0;
    const sane = !(h.prevClose > 0) || Math.abs(h.price / h.prevClose - 1) <= 0.105;
    const rules = [
      ['stop', h.stop, p => p <= h.stop, p => p >= h.stop * 1.01],
      ['target', h.target, p => p >= h.target, p => p <= h.target * 0.99],
    ];
    for (const [kind, lv, hit, back] of rules) {
      const key = h.code + ':' + kind;
      if (!held || !(lv > 0)) { delete st[key]; continue; }          // 賣光 / 沒設價位 → 清掉
      if (!sane) continue;
      if (st[key] && st[key].level !== lv) delete st[key];            // 改了價位 → 重新起算
      if (st[key] && back(h.price)) delete st[key];                   // 回到安全區 → 重新起算
      if (!st[key] && hit(h.price)) { st[key] = { level: lv, price: h.price, at: stamp }; fire.push({ kind, h, key }); }
    }
  }
  data.alerts = st;
  return fire;
}
export function alertText(fire, stamp) {
  const n2 = x => (+x).toLocaleString('en-US', { maximumFractionDigits: 2 });
  const pct = x => (x >= 0 ? '+' : '') + (x * 100).toFixed(1) + '%';
  const L = [];
  for (const kind of ['stop', 'target']) {
    const xs = fire.filter(f => f.kind === kind);
    if (!xs.length) continue;
    L.push(kind === 'stop' ? `⚠ 停損提醒 ${stamp.slice(11, 16)}` : `🎯 目標價提醒 ${stamp.slice(11, 16)}`);
    for (const { h } of xs) {
      L.push(`${h.code} ${(h.name || '').slice(0, 8)} 現價 ${n2(h.price)} ${kind === 'stop' ? '≤ 停損' : '≥ 目標'} ${n2(kind === 'stop' ? h.stop : h.target)}`);
      const day = h.prevClose > 0 ? `今日 ${pct(h.price / h.prevClose - 1)}` : '';
      const vs = h.cost > 0 ? `成本 ${n2(h.cost)}(${pct(h.price / h.cost - 1)})` : '';
      if (day || vs) L.push([day, vs].filter(Boolean).join('｜'));
    }
    L.push(kind === 'stop' ? (xs.some(({ h }) => h.stopAuto > 0 && h.stop === h.stopAuto) ? '停損是照持股成本自動算的,執不執行由你決定。' : '停損是你自己設的,執不執行由你決定。') : '目標價是你自己設的,要不要賣由你決定。');
  }
  return L.join('\n');
}

// ─── 排程斷線偵測:盤中排程(Cloudflare cron 每 10 分)漏跑時,下一次任何來源跑到這裡就發現「中間空了很久」
// 2026-10-02 Cloudflare 的 */10 cron 被換掉,整個早上沒觸發,只有開網頁時才補到價 → 加這個讓它自己喊。
// prev = 上次的 priceUpdated、stamp = 現在(都是台北 'YYYY-MM-DD HH:MM')。只看平日 09:00–14:00。
// 同一天 → 距上次超過 limit 分;前一天以前 → 今天 09:00 起算超過 limit 分還沒第一筆。回傳 { gap, last } 或 null。
export function scheduleGap(prev, stamp, limit = 30) {
  const day = stamp.slice(0, 10), mins = s => +s.slice(11, 13) * 60 + +s.slice(14, 16);
  const dow = new Date(day + 'T00:00:00Z').getUTCDay();
  const now = mins(stamp);
  if (dow === 0 || dow === 6 || now < 9 * 60 || now > 14 * 60) return null;
  const p = String(prev || '');
  const gap = p.slice(0, 10) === day ? now - mins(p) : now - 9 * 60;
  return gap > limit ? { gap, last: p ? (p.slice(0, 10) === day ? p.slice(11, 16) : p) : '從未' } : null;
}
// 一天只喊一次:狀態記在 data.alerts['sched:YYYY-MM-DD'],舊日期的順手清掉。回傳要發的文字或 ''
export function scheduleGapAlert(data, prev, stamp, trigger) {
  const g = scheduleGap(prev, stamp);
  const st = data.alerts && typeof data.alerts === 'object' ? data.alerts : (data.alerts = {});
  const key = 'sched:' + stamp.slice(0, 10);
  for (const k of Object.keys(st)) if (k.startsWith('sched:') && k !== key) delete st[k];
  if (!g || st[key]) return '';
  st[key] = { at: stamp, gap: g.gap };
  const by = { schedule: 'GitHub 備援排程', workflow_dispatch: '手動 / 網頁 / Cloudflare 觸發' }[trigger] || trigger || '未知來源';
  return [
    `⚠ 股價排程可能停了 ${stamp.slice(11, 16)}`,
    `上次更新 ${g.last},中間 ${g.gap} 分鐘沒有自動更新`,
    `這次由「${by}」補上`,
    '請檢查 Cloudflare Worker 的 Cron Triggers 是否還有 */10 1-5 * * *(cloudflare/README.md)',
  ].join('\n');
}

// ─── 大盤反彈追蹤盤中提醒(使用者 2026-12-17 要求盤前 / 盤中 / 盤後都要提醒)
// kd = chips/data/latest.json 的 kd(前一交易日盤後算好:K/D、明天交叉價 next、滿足區 zone、接近線 near_line、機率參數 prob)
// 每種事件一天只發一次,狀態記在 data.alerts['ix:YYYY-MM-DD:種類'];舊日期順手清掉。回傳要發的文字或 ''
const ncdf = x => { const t = 1 / (1 + 0.3275911 * Math.abs(x) / Math.SQRT2), y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x / 2); return 0.5 * (1 + (x >= 0 ? y : -y)); };
export function probAt(price, prob) {           // 跟 chips/scripts/kd.py prob_at 同一套:20 日內碰到(35%/45%/近20日波動的區間)、比跌破停損參考先到
  if (!prob || !(price > 0)) return [];
  const sig = [...new Set([0.35, 0.45, (prob.rv || 45) / 100])], out = [];
  for (const r of prob.rows || []) {
    if (r.target <= price * 1.001) continue;
    const b = Math.log(r.target / price), dn = prob.floor < price ? Math.log(price / prob.floor) : 0;
    const h = sig.map(s => 2 * (1 - ncdf(b / (s * Math.sqrt(20 / 250)))));
    out.push({ name: r.name, target: r.target, p20: [Math.round(Math.min(...h) * 100), Math.round(Math.max(...h) * 100)], first: dn > 0 ? Math.round(dn / (b + dn) * 100) : null });
  }
  return out;
}
// 進場計畫(chips/entry_plan.json):到價那批的下單明細;張數 = target − 目前庫存,沒設 target 就用預算 ÷ 現價取整張。回傳 [{ n, level, lines }]
export function planOrders(plan, kd, holdings, taiex) {
  if (!plan || !plan.enabled || plan.paused || !(taiex > 0) || taiex <= plan.stop) return [];
  const n0 = x => Math.round(x).toLocaleString('en-US'), out = [];
  for (const b of plan.batches || []) {
    const level = b.level === 'zone_hi' ? ((kd && kd.buy_zone) || [])[1] : b.level;
    if (b.done || !(level > 0) || taiex > level) continue;
    let sum = 0, miss = false;
    // 有 target(這批買完後該持有的總張數)→ 只買還差的張數,分批買時庫存一更新就自動扣掉;沒有才用預算 ÷ 現價
    const held = code => +((holdings || []).find(x => x.code === code) || {}).lots || 0;
    const need = b.target && Object.fromEntries(Object.entries(b.target).map(([c, t]) => [c, Math.max(0, Math.round(t - held(c)))]));
    if (need && !Object.values(need).some(v => v > 0)) continue;            // 都買齊了,不發
    const lines = Object.entries(need || b.budget).filter(([, v]) => v > 0).map(([code, v]) => {
      const h = (holdings || []).find(x => x.code === code), px = h && h.price;
      if (!(px > 0)) { miss = true; return `${code} ${need ? `買 ${v} 張,` : ''}抓不到現價,請看券商報價`; }
      const lots = need ? v : Math.max(1, Math.round(v / px / 1000)), amt = lots * px * 1000; sum += amt;
      return `${code} 買 ${lots} 張 × ${px} 元 ≈ ${(amt / 10000).toFixed(1)} 萬`;
    });
    if (!miss) lines.push(`合計約 ${(sum / 10000).toFixed(1)} 萬(未含手續費)`);
    out.push({ n: b.n, level, lines: [`🛒 進場計畫第 ${b.n} 批到價(大盤 ≤ ${n0(level)})`, ...lines] });
  }
  return out;
}

// 每週分批買(entry_plan.json weekly):當天 12:50 起發一次買單。張數 = 這天買完該持有的 − 目前庫存(多買自動扣、漏買自動補;算法同 chips/scripts/daily_plan.py)
// 減碼警報中 / 大盤跌破停買線 → 改發「先不買」;大盤已到第 1 批價位 → planOrders 會發整批,這裡不發。回 { key, text } 或 null
export function weeklyAlert(data, plan, latest, taiex, stamp) {
  const day = stamp.slice(0, 10), key = `ix:${day}:weekly`, st = data.alerts && typeof data.alerts === 'object' ? data.alerts : (data.alerts = {});
  const hhmm = stamp.slice(11, 16), orders = ((plan || {}).weekly || {}).orders || [], b = ((plan || {}).batches || []).find(x => x.n === 1 && !x.done);
  if (!plan || !plan.enabled || !b || !b.target || st[key] || hhmm < '12:50' || hhmm > '13:30' || !orders.some(o => o.date === day)) return null;
  const hs = data.holdings || [], rows = [];
  let sum = 0;
  for (const [code, t] of Object.entries(b.target)) {
    const h = hs.find(x => x.code === code) || {}, later = orders.filter(o => o.date > day).reduce((s, o) => s + (o[code] || 0), 0);
    const lots = Math.round(t - later - (+h.lots || 0));
    if (lots > 0) { rows.push(`${code} 買 ${lots} 張` + (h.price > 0 ? ` × ${h.price} ≈ ${(lots * h.price / 10).toFixed(1)} 萬` : '')); sum += lots * (h.price || 0) / 10; }
  }
  if (!rows.length) return null;
  const kd = (latest || {}).kd || {}, hi = (kd.buy_zone || [])[1], off = plan.paused || (taiex > 0 && taiex <= plan.stop) ? `大盤 ${Math.round(taiex)} 在停買線 ${plan.stop} 附近或以下` : ((latest || {}).derisk || {}).active ? '減碼警報中(第 5 條)' : '';
  if (!off && hi > 0 && taiex > 0 && taiex <= hi) return null;
  st[key] = { at: stamp, taiex };
  return { key, text: (off ? [`⛔ 今天的分批買先不要買 ${hhmm}`, off, '原定:', ...rows] : [`🛒 今天的分批買 ${hhmm}`, ...rows, `合計約 ${sum.toFixed(1)} 萬(未含手續費)`, '買完記得到網站更新張數和成本']).join('\n') };
}

export function indexAlerts(data, kd, kdDate, taiex, stamp, plan) {
  const st = data.alerts && typeof data.alerts === 'object' ? data.alerts : (data.alerts = {});
  const day = stamp.slice(0, 10), hhmm = +stamp.slice(11, 13) * 100 + +stamp.slice(14, 16);
  for (const k of Object.keys(st)) if (k.startsWith('ix:') && !k.startsWith('ix:' + day)) delete st[k];
  if (!kd || !(kd.k >= 0) || !(taiex > 0) || !kdDate || kdDate.replace(/\//g, '-') >= day) return '';   // 只用前一交易日盤後的 kd
  const n0 = x => Math.round(x).toLocaleString('en-US'), ev = [];
  const once = (kind, cond, text) => { const key = `ix:${day}:${kind}`; if (cond && !st[key]) { st[key] = { at: stamp, taiex }; ev.push({ key, text }); } };
  const [zlo, zhi] = kd.zone || [], nx = kd.next || {}, floor = (kd.prob || {}).floor;
  if (nx.close > 0 && hhmm >= 1200) {
    const g = nx.type === 'golden';
    once('cross', g ? taiex >= nx.close : taiex <= nx.close,
      `🔔 盤中 KD 試算:若收在現價,KD 會${g ? (nx.low ? '③低檔黃金交叉' : '黃金交叉') : '死亡交叉'}(收盤${g ? '≥' : '≤'} ${n0(nx.close)} 成立)`);
  }
  once('near', kd.near_line > 0 && taiex >= kd.near_line && !(zlo > 0 && taiex >= zlo), `📈 接近滿足區:離下緣 ${n0(zlo)} 剩 ${((zlo / taiex - 1) * 100).toFixed(1)}%`);
  once('zone', zlo > 0 && taiex >= zlo && taiex < zhi, `🔔 已進滿足區 ${n0(zlo)}～${n0(zhi)}`);
  once('top', zhi > 0 && taiex >= zhi, `🔔 已超過滿足區上緣 ${n0(zhi)}`);
  const bz = kd.buy_zone || [];                                        // 回檔買回區(提醒④):盤中跌進區內 / 跌破下緣各發一次
  once('buy', bz[1] > 0 && taiex <= bz[1] && taiex >= bz[0], `📉 回檔提醒④:跌進回檔買回區 ${n0(bz[0])}～${n0(bz[1])}`);
  once('buylow', bz[0] > 0 && taiex < bz[0], `📉 回檔提醒④:跌破回檔買回區下緣 ${n0(bz[0])}(回檔比預期深)`);
  for (const o of planOrders(plan, kd, data && data.holdings, taiex)) once('plan' + o.n, true, o.lines.join('\n'));
  once('floor', floor > 0 && taiex <= floor, `⚠ 跌破近 60 日最低 ${n0(floor)}:破底翻失敗風險,反彈機率要重算`);
  if (!ev.length) return '';
  const L = [`🐶 大盤反彈追蹤 ${stamp.slice(11, 16)}`, `加權 ${n0(taiex)}(K ${kd.k} / D ${kd.d} 為前一交易日)`, ...ev.map(e => e.text)];
  for (const r of probAt(taiex, kd.prob).filter(r => r.name.startsWith('滿足區')))
    L.push(`${r.name} ${n0(r.target)}:20日內 ${r.p20[0]}~${r.p20[1]}%` + (r.first != null ? `｜比破 ${n0(floor)} 先到 ${r.first}%` : ''));
  const ws = (data && data.holdings || []).filter(h => h.watch && h.price > 0);   // 觀察清單(等買回的 00878 / 0050):跟提醒一起帶現價
  if (ws.length) L.push('觀察:' + ws.map(h => `${h.code} ${h.price}` + (h.prevClose > 0 ? `(${((h.price / h.prevClose - 1) * 100).toFixed(2)}%)` : '')).join('｜'));
  L.push('盤中價會變,以收盤為準;不是投資建議。');
  indexAlerts.lastKeys = ev.map(e => e.key);
  return L.join('\n');
}
