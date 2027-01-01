"""進場燈號(每天盤後;使用者 2027-01-01 要求,跟減碼警報成對)。看「便宜了沒、賣壓退了沒」,不是見底預測。
六個燈(門檻在 chips/entry_lights.json):
  便宜:① 離近一年最高收盤 ≤ -20% ② 比季線(60 日均)低 ≥ 8% ③ 融資 20 日減 ≥ 8%
  轉強(近 20 個交易日內發生過就亮):④ 外資 10 日合計由賣轉買 ⑤ 跌深後收盤連 2 天站回月線 ⑥ KD 低檔金叉(收盤近似算法)
回測用收盤價、不含息;單燈樣本很少,燈數只描述現況。狀態每天從歷史重播算出,不另存檔。"""
import json, os

CFG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "entry_lights.json")
DEFAULT = {"enabled": True, "high_days": 250, "high_pct": -20.0, "ma60_pct": -8.0, "margin_days": 20, "margin_pct": -8.0,
           "recent": 20, "foreign_sold_pct": -3.0, "fall_pct": -10.0, "k_low": 20}

def load_cfg(path=CFG_FILE):
    try:
        with open(path, encoding="utf-8") as f: return {**DEFAULT, **json.load(f)}
    except (OSError, ValueError): return dict(DEFAULT)

def row(x):
    """當日 json / 回測原始資料 → 一列;沒有收盤價回 None。融資是沿用前一日的值(margin_note)也照用,誤差很小"""
    ix = x.get("index") or {}
    if not ix.get("close"): return None
    return {"date": x["date"], "close": ix["close"], "amount": ix.get("amount_yi"), "foreign": (x.get("inst") or {}).get("外資"), "margin": x.get("margin")}

def series(rows):
    """一次算好各天的指標(回測與每日共用)"""
    C = [r["close"] for r in rows]; N = len(C); K = [50.0] * N; D = [50.0] * N; M = []
    for r in rows: M.append(r.get("margin") or (M[-1] if M else None))
    for i in range(8, N):
        a, b = min(C[i - 8:i + 1]), max(C[i - 8:i + 1]); v = (C[i] - a) / (b - a) * 100 if b > a else 50
        K[i] = K[i - 1] * 2 / 3 + v / 3; D[i] = D[i - 1] * 2 / 3 + K[i] / 3
    def ma(n, i): return sum(C[i - n + 1:i + 1]) / n
    def fp(i):
        w = [r for r in rows[max(0, i - 9):i + 1] if r.get("foreign") is not None and r.get("amount")]
        return sum(r["foreign"] for r in w) / sum(r["amount"] for r in w) * 100 if w else 0.0
    return C, M, K, D, ma, [fp(i) for i in range(N)]

def lights_at(i, S, cfg):
    C, M, K, D, ma, F = S; n = cfg["margin_days"]
    hi = (C[i] / max(C[max(0, i - cfg["high_days"] + 1):i + 1]) - 1) * 100
    q = (C[i] / ma(60, i) - 1) * 100
    mg = (M[i] / M[i - n] - 1) * 100 if M[i] and M[i - n] else None
    def last(f):                                                        # 近 recent 日內最近一次發生在哪天
        return next((j for j in range(i, max(i - cfg["recent"], 62), -1) if f(j)), None)
    above = lambda j: C[j] > ma(20, j) and C[j - 1] > ma(20, j - 1)
    e4 = last(lambda j: F[j] > 0 >= F[j - 1] and min(F[j - 20:j]) < cfg["foreign_sold_pct"])
    e5 = last(lambda j: above(j) and not above(j - 1) and (min(C[j - 19:j + 1]) / max(C[j - 59:j + 1]) - 1) * 100 <= cfg["fall_pct"])
    e6 = last(lambda j: K[j] > D[j] and K[j - 1] <= D[j - 1] and min(K[j - 1], D[j - 1]) <= cfg["k_low"])
    return [hi <= cfg["high_pct"], q <= cfg["ma60_pct"], mg is not None and mg <= cfg["margin_pct"], e4 is not None, e5 is not None, e6 is not None], (hi, q, mg, e4, e5, e6)

def evaluate(rows, cfg=None):
    """rows 由舊到新,最後一筆是今天。不到一年歷史 / 今天外資缺 → None(寧可不報)"""
    cfg = {**DEFAULT, **(cfg or {})}
    if len(rows) < cfg["high_days"] or rows[-1].get("foreign") is None: return None
    S = series(rows); i = len(rows) - 1; L, (hi, q, mg, e4, e5, e6) = lights_at(i, S, cfg)
    L0, _ = lights_at(i - 1, S, cfg); cnt, cheap, turn = sum(L), sum(L[:3]), sum(L[3:])
    mk = lambda b: "🟢" if b else "⚪"; dt = lambda e: rows[e]["date"][5:] if e is not None else f"近 {cfg['recent']} 日沒有"
    diff = f"(昨 {sum(L0)})" if sum(L0) != cnt else ""
    head = f"🟢 進場燈號 {cnt}/6{diff}:便宜 {cheap}/3、轉強 {turn}/3"
    NM = ["離一年高", "離季線", "融資減", "外資轉買", "站回月線", "KD低檔金叉"]
    lines = [head, f"{mk(L[0])} 離一年高 {hi:+.1f}%(≤ {cfg['high_pct']:g}% 亮)", f"{mk(L[1])} 離季線 {q:+.1f}%(≤ {cfg['ma60_pct']:g}% 亮)",
             f"{mk(L[2])} 融資 {cfg['margin_days']} 日 " + (f"{mg:+.1f}%" if mg is not None else "沒有資料") + f"(≤ {cfg['margin_pct']:g}% 亮)",
             f"{mk(L[3])} 外資 10 日由賣轉買:{dt(e4)}", f"{mk(L[4])} 跌深後站回月線 2 天:{dt(e5)}", f"{mk(L[5])} KD 低檔金叉(收盤近似):{dt(e6)}"]
    return {"count": cnt, "prev": sum(L0), "cheap": cheap, "turn": turn, "lights": L, "high_pct": round(hi, 1), "ma60_pct": round(q, 1),
            "margin_pct": round(mg, 1) if mg is not None else None, "head": head,
            "short": "亮:" + ("、".join(n for n, b in zip(NM, L) if b) or "無") + f"｜離一年高 {hi:+.1f}%", "lines": lines}
