"""減碼警報(每天盤後;使用者 2027-01-01 要求,起因:2026/10~11 大盤 49,822 → 36,033 沒有出場依據)。
三個燈(門檻在 chips/derisk.json):
  ① 收盤連 2 天低於月線(20 日均) ② 外資現貨近 10 日合計賣超 ≥ 同期成交值 2% ③ 美元/台幣近 20 個交易日升 ≥ 1%(台幣貶)
三燈同一天全亮 → 警報成立;之後收盤連 2 天站回月線才解除(中間燈滅也算警報中)。
回測 2016/12~2026/12:獨立觸發 35 次,40 日內再跌 >8% 只有 11 次(約 2/3 假警報);最大回落 -32% → 約 -22%,報酬差不多。
只用來減少大跌傷害,不是預測;狀態每天從歷史重播算出,不另存檔。"""
import json, os

CFG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "derisk.json")
DEFAULT = {"enabled": True, "ma": 20, "days": 2, "foreign_days": 10, "foreign_pct": -2.0, "fx_days": 20, "fx_pct": 1.0}

def load_cfg(path=CFG_FILE):
    try:
        with open(path, encoding="utf-8") as f: return {**DEFAULT, **json.load(f)}
    except (OSError, ValueError): return dict(DEFAULT)

def row(x):
    """當日 json / 回測原始資料 → 一列;沒有收盤價回 None"""
    ix = x.get("index") or {}
    if not ix.get("close"): return None
    return {"date": x["date"], "close": ix["close"], "amount": ix.get("amount_yi"),
            "foreign": (x.get("inst") or {}).get("外資"), "fx": (x.get("fx") or {}).get("usdtwd")}

def evaluate(rows, cfg=None):
    """rows 由舊到新,最後一筆是今天。資料不足 / 今天外資或成交值缺 → None(寧可不報,不拿缺的當 0)"""
    cfg = {**DEFAULT, **(cfg or {})}; n, k = cfg["ma"], cfg["days"]; need = max(n + k, cfg["fx_days"] + 1)
    if len(rows) < need or rows[-1].get("foreign") is None or not rows[-1].get("amount"): return None
    C = [r["close"] for r in rows]; fx = []
    for r in rows: fx.append(r.get("fx") or (fx[-1] if fx else None))
    ma = lambda i: sum(C[i - n + 1:i + 1]) / n
    def lights(i):
        w = [r for r in rows[max(0, i - cfg["foreign_days"] + 1):i + 1] if r.get("foreign") is not None and r.get("amount")]
        fp = sum(r["foreign"] for r in w) / sum(r["amount"] for r in w) * 100 if w else 0.0
        f0 = fx[i - cfg["fx_days"]]; xp = (fx[i] / f0 - 1) * 100 if fx[i] and f0 else None
        return [all(C[i - j] < ma(i - j) for j in range(k)), fp <= cfg["foreign_pct"], xp is not None and xp >= cfg["fx_pct"]], fp, xp
    on = False; since = None; event = None
    for i in range(need - 1, len(rows)):
        event = None
        if on and all(C[i - j] > ma(i - j) for j in range(k)): on, since, event = False, None, "off"
        elif not on and all(lights(i)[0]): on, since, event = True, i, "on"
    i = len(rows) - 1; L, fp, xp = lights(i); m = ma(i); cnt = sum(L); mk = lambda b: "🔴" if b else "⚪"
    day = i - since + 1 if on else 0
    if event == "on": head = "🚨 減碼警報成立:三燈全亮 → 波動大的 ETF 考慮減一半,計畫外不加碼"
    elif on: head = f"🚨 減碼警報中(第 {day} 天):收盤連 {k} 天站回月線才解除"
    elif event == "off": head = f"✅ 減碼警報解除:收盤連 {k} 天站回月線"
    elif cnt: head = f"⚠ 減碼警報 {cnt}/3:還沒成立,計畫外先不加碼"
    else: head = "減碼警報 0/3:沒有亮燈"
    lines = [head, f"{mk(L[0])} 收盤連 {k} 天低於月線:今天{'低' if C[i] < m else '高'}於月線 {m:,.0f}({(C[i] / m - 1) * 100:+.1f}%)",
             f"{mk(L[1])} 外資 {cfg['foreign_days']} 日買賣超佔成交 {fp:+.1f}%(≤ {cfg['foreign_pct']:g}% 亮)",
             f"{mk(L[2])} 美元/台幣 {cfg['fx_days']} 日 " + (f"{xp:+.1f}%" if xp is not None else "沒有資料") + f"(≥ +{cfg['fx_pct']:g}% 亮)"]
    return {"active": on, "event": event, "count": cnt, "lights": L, "day": day, "since": rows[since]["date"] if on else None,
            "ma20": round(m), "foreign_pct": round(fp, 2), "fx_pct": round(xp, 2) if xp is not None else None, "head": head,
            "short": f"月線{'下' if C[i] < m else '上'} {(C[i] / m - 1) * 100:+.1f}%{'🔴' if L[0] else ''}｜外資10日 {fp:+.1f}%{'🔴' if L[1] else ''}｜台幣20日 "
                     + (f"{'貶' if xp >= 0 else '升'} {abs(xp):.1f}%" if xp is not None else "缺") + ("🔴" if L[2] else ""), "lines": lines}
