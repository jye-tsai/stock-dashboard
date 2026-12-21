# -*- coding: utf-8 -*-
"""kd.py ─ 大盤日 KD(9,3,3)與「反彈滿足區」提醒(純計算,不連網;資料由 fetch_all.kd_live 抓)。
使用者要的提醒(2026-11-23 設定,門檻在 chips/kd_alert.json,可以直接改數字):
  第一段 hot  :收盤接近滿足區(離下緣 near_pct% 以內或更高)而且 K ≥ k_hot(超買)
  第二段 cross:近 recent_days 日收盤到過「接近」的位置,而且今天 KD 高檔死亡交叉(昨天 K≥D、今天 K<D,昨天 K 或 D ≥ cross_min)
  第三段 low  :(2026-12-16 加)低檔黃金交叉 ─ 昨天 K<D、今天 K>D,而且昨天 K 或 D ≤ low_k(預設 20);代表反彈可能開始,不看離滿足區多遠
三段都只描述指標狀態,不是買賣建議。"""
import os, json

DEFAULT = {"enabled": True, "zone_lo": 39546, "zone_hi": 40991, "near_pct": 2.0,
           "k_hot": 80, "cross_min": 70, "recent_days": 5, "low_k": 20, "low_cross": True, "n": 9, "min_days": 30,
           "buy_enabled": True, "buy_lo": 35500, "buy_hi": 36500, "buy_k": 20, "buy_auto": False}

BUY_ZONE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "buy_zone.json")

def load_cfg(path, zone_file=None):
    """kd_alert.json 為底;buy_auto 開著時,chips/data/buy_zone.json(每天盤後自動調整的回檔買回區)蓋過 buy_lo / buy_hi"""
    cfg = dict(DEFAULT)
    try:
        with open(path, encoding="utf-8") as f: cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULT})
    except (OSError, ValueError): pass
    if cfg.get("buy_auto"):
        try:
            with open(zone_file or BUY_ZONE_FILE, encoding="utf-8") as f: z = json.load(f)
            if z.get("lo") and z.get("hi") and z["lo"] < z["hi"]: cfg["buy_lo"], cfg["buy_hi"] = int(z["lo"]), int(z["hi"])
        except (OSError, ValueError): pass
    return cfg

def kd_series(highs, lows, closes, n=9):
    """台灣慣用的 KD:RSV = (收盤 − n 日最低) / (n 日最高 − n 日最低) × 100;K = 2/3 前 K + 1/3 RSV;D = 2/3 前 D + 1/3 K;起始 50。
    回傳從第 n 天起每天的 (K, D)。資料不足回空 list。"""
    out = []; k = d = 50.0
    for i in range(n - 1, len(closes)):
        hh, ll = max(highs[i - n + 1:i + 1]), min(lows[i - n + 1:i + 1])
        rsv = 50.0 if hh == ll else (closes[i] - ll) / (hh - ll) * 100
        k = k * 2 / 3 + rsv / 3; d = d * 2 / 3 + k / 3
        out.append((k, d))
    return out

def evaluate(highs, lows, closes, cfg=None):
    """回 {k, d, prev_k, prev_d, close, near, stage, text, alert};天數不夠(KD 還沒收斂)回 None。"""
    cfg = cfg or DEFAULT
    if not cfg.get("enabled", True): return None
    if not (len(highs) == len(lows) == len(closes)) or len(closes) < max(cfg["min_days"], cfg["n"] + 1): return None
    kd = kd_series(highs, lows, closes, cfg["n"])
    (pk, pd_), (k, d) = kd[-2], kd[-1]
    c = closes[-1]; lo, hi = cfg["zone_lo"], cfg["zone_hi"]
    line = lo * (1 - cfg["near_pct"] / 100)                       # 「接近」門檻
    near = c >= line
    near_recent = max(closes[-cfg["recent_days"]:]) >= line
    hot = k >= cfg["k_hot"]
    cross = pk >= pd_ and k < d and max(pk, pd_) >= cfg["cross_min"]
    low = cfg.get("low_cross", True) and pk < pd_ and k > d and min(pk, pd_) <= cfg["low_k"]
    stage = "cross" if (cross and near_recent) else ("hot" if (near and hot) else ("low" if low else None))
    where = (f"已進滿足區 {lo:,.0f}～{hi:,.0f}" if lo <= c <= hi else f"已超過滿足區上緣 {hi:,.0f}" if c > hi
             else f"離滿足區下緣 {lo:,.0f} 還差 {(lo - c) / c * 100:.1f}%")
    text = f"大盤日 KD(9,3,3) K {k:.1f} / D {d:.1f}(昨 {pk:.1f} / {pd_:.1f});收盤 {c:,.0f},{where}"
    alert = None
    if stage == "hot":
        alert = f"🔔 反彈提醒①:收盤 {c:,.0f} {where},KD 進超買(K {k:.1f} ≥ {cfg['k_hot']})"
    elif stage == "cross":
        alert = f"🔔🔔 反彈提醒②:KD 高檔死亡交叉(K {pk:.1f}→{k:.1f} 跌破 D {d:.1f}),收盤 {c:,.0f} {where}"
    elif stage == "low":
        alert = f"🔔 反彈提醒③:KD 低檔黃金交叉(K {pk:.1f}→{k:.1f} 突破 D {d:.1f}),反彈可能開始;收盤 {c:,.0f},{where}"
    # 回檔買回提醒④(2026-12-18 使用者賣出 00981A / 0050 後要求):只在「剛進入」時發,避免天天重複
    buy = None
    if cfg.get("buy_enabled", True) and len(closes) >= 2:
        blo, bhi, bk, pc = cfg["buy_lo"], cfg["buy_hi"], cfg["buy_k"], closes[-2]
        why = []
        if pc > bhi >= c: why.append(f"收盤 {c:,.0f} 跌進回檔買回區 {blo:,.0f}～{bhi:,.0f}")
        if pc >= blo > c: why.append(f"收盤 {c:,.0f} 跌破回檔買回區下緣 {blo:,.0f}(回檔比預期深)")
        if pk > bk >= k: why.append(f"KD 回到低檔(K {pk:.1f}→{k:.1f} ≤ {bk})")
        if why: buy = "📉 回檔提醒④:" + ";".join(why)
    if buy: alert = (alert + "\n" + buy) if alert else buy
    return {"k": round(k, 1), "d": round(d, 1), "prev_k": round(pk, 1), "prev_d": round(pd_, 1), "close": c,
            "near": near, "stage": stage, "text": text, "alert": alert, "buy_alert": buy,
            "zone": [lo, hi], "near_line": round(line), "k_raw": k, "d_raw": d,
            "buy_zone": [cfg["buy_lo"], cfg["buy_hi"]] if cfg.get("buy_enabled", True) else None}

# ─────────────── 反彈目標機率表(2026-12-16 使用者要求每天追蹤) ───────────────
from math import log as _ln, sqrt as _sqrt, erf as _erf
def _ncdf(x): return 0.5 * (1 + _erf(x / _sqrt(2)))

def rebound_prob(highs, lows, closes, cfg=None):
    """從今天收盤算各反彈目標「N 日內收盤碰到」的機率與「比跌破近 60 日低點先到」的機率。
    模型:不預設漲跌方向的隨機漫步(對數價格),年化波動取 35% / 45% / 近 20 日實際波動,給區間(低~高);
    先到機率 = 往下距離 /(往上距離+往下距離)(對數),跟波動無關。只描述距離與波動,不是預測。"""
    cfg = cfg or DEFAULT
    if len(closes) < 61: return None
    c = closes[-1]; floor = min(lows[-60:])
    rets = [_ln(closes[i] / closes[i - 1]) for i in range(len(closes) - 20, len(closes))]
    m = sum(rets) / len(rets); rv = _sqrt(sum((x - m) ** 2 for x in rets) / (len(rets) - 1)) * _sqrt(250)
    sigmas = sorted({0.35, 0.45, round(rv, 3)})
    ma = lambda n: sum(closes[-n:]) / n
    cand = [("5 日均", ma(5)), ("20 日均", ma(20)), ("滿足區下緣", cfg["zone_lo"]), ("滿足區上緣", cfg["zone_hi"]),
            ("近 20 日高", max(highs[-20:]))]
    rows = []
    for name, t in sorted(cand, key=lambda x: x[1]):
        if t <= c * 1.001: continue
        b = _ln(t / c); dn = _ln(c / floor) if floor < c else 0.0
        hit = lambda days: [2 * (1 - _ncdf(b / (s * _sqrt(days / 250)))) for s in sigmas]
        h20, h60 = hit(20), hit(60)
        first = dn / (b + dn) if dn > 0 else None
        rows.append({"name": name, "target": round(t), "up_pct": round((t / c - 1) * 100, 1),
                     "p20": [round(min(h20) * 100), round(max(h20) * 100)], "p60": [round(min(h60) * 100), round(max(h60) * 100)],
                     "first": None if first is None else round(first * 100)})
    lines = [f"從收盤 {c:,.0f} 起算;下檔停損參考 = 近 60 日最低 {floor:,.0f};年化波動 35%／45%／近 20 日 {rv * 100:.0f}%"]
    for r in rows:
        lines.append(f"{r['name']} {r['target']:,}(+{r['up_pct']}%):20 日內 {r['p20'][0]}～{r['p20'][1]}%、60 日內 {r['p60'][0]}～{r['p60'][1]}%"
                     + (f"、比跌破 {floor:,.0f} 先到 {r['first']}%" if r["first"] is not None else ""))
    if not rows: lines.append("收盤已在所有目標之上")
    return {"close": c, "floor": round(floor), "rv": round(rv * 100, 1), "rows": rows, "lines": lines}

def next_cross(k, d, h8, l8):
    """下一個交易日收盤要到多少,KD 才會交叉(假設明天高低點不超出前 8 天範圍)。
    K_new = 2/3K + RSV/3;K_new > D_new ⇔ K_new > D ⇔ RSV > 3D − 2K。回 {type: golden|death, close}。"""
    rsv = max(0.0, min(100.0, 3 * d - 2 * k))
    close = l8 + rsv / 100 * (h8 - l8)
    return {"type": "golden" if k < d else "death", "close": round(close), "rsv": round(rsv, 1)}

def prob_at(price, prob):
    """拿盤後存的機率參數(目標價、停損參考、波動),換成新的價位(夜盤 / 盤中)重算;回同格式 rows"""
    if not prob or not price: return []
    sig = sorted({0.35, 0.45, (prob.get("rv") or 45) / 100}); floor = prob["floor"]; out = []
    for r in prob.get("rows") or []:
        t = r["target"]
        if t <= price * 1.001: continue
        b = _ln(t / price); dn = _ln(price / floor) if floor < price else 0.0
        h20 = [2 * (1 - _ncdf(b / (s * _sqrt(20 / 250)))) for s in sig]
        out.append({"name": r["name"], "target": t, "up_pct": round((t / price - 1) * 100, 1),
                    "p20": [round(min(h20) * 100), round(max(h20) * 100)],
                    "first": round(dn / (b + dn) * 100) if dn > 0 else None})
    return out
