"""進場點位檢討(每天盤後):使用者 2026-12-21 要求「每天收盤觀察所有指標來調整進場點位」。
只給建議,不自動改 chips/kd_alert.json 的 buy_lo / buy_hi;使用者確認後才改 json。

規則(都是參考值,不是預測):
- 建議回檔區 = 這波反彈(近 60 日最低 → 之後最高)的 0.5～0.618 回檔位,四捨五入到百位
- 狀態:收盤跌破近 60 日最低 → 暫停;連續 5 天收在 20 日均之上 → 考慮改定期定額(作戰圖第 4 條);
        收盤跌破 5 日均 → 準備;其餘 → 等回檔
- 參考訊號:20 日均 / 5 日均位置、K 是否過 80、外資台指期淨空增減、目前買回區上緣 20 日內碰到機率、總經燈號(盤前算的)"""
from math import log as _ln, sqrt as _sqrt, erf as _erf

def _ncdf(x): return 0.5 * (1 + _erf(x / _sqrt(2)))
def _r100(x): return int(round(x / 100.0)) * 100

def review(highs, lows, closes, kd=None, cfg=None, fut=None, lights=None):
    """highs / lows / closes:由舊到新、最後一筆是今天。kd = KD.evaluate 結果;cfg = kd_alert.json;
    fut = {"net": 外資台指期淨口數, "day_net": 今日增減};lights = 盤前總經燈號 dict。回 {status, zone, lines, ...} 或 None"""
    if len(closes) < 61: return None
    cfg = cfg or {}; kd = kd or {}; c = closes[-1]
    ma = lambda n, end=None: sum(closes[(end or len(closes)) - n:(end or len(closes))]) / n
    ma5, ma20 = ma(5), ma(20)
    above = 0                                                      # 連續幾天收在 20 日均之上
    for i in range(len(closes), 20, -1):
        if closes[i - 1] > ma(20, i): above += 1
        else: break
    i_lo = min(range(len(lows) - 60, len(lows)), key=lambda i: lows[i]); swing_lo = lows[i_lo]
    swing_hi = max(highs[i_lo:]); rng = swing_hi - swing_lo
    z_hi, z_lo = _r100(swing_hi - 0.5 * rng), _r100(swing_hi - 0.618 * rng)
    b_lo, b_hi = cfg.get("buy_lo", 35500), cfg.get("buy_hi", 36500)
    rets = [_ln(closes[i] / closes[i - 1]) for i in range(len(closes) - 20, len(closes))]
    m = sum(rets) / 20; rv = _sqrt(sum((x - m) ** 2 for x in rets) / 19) * _sqrt(250)
    def p20(t):
        b = abs(_ln(t / c)); ps = [2 * (1 - _ncdf(b / (s * _sqrt(20 / 250)))) for s in sorted({0.35, 0.45, rv})]
        return [round(min(ps) * 100), round(max(ps) * 100)]
    k, d = kd.get("k"), kd.get("d")
    if c < swing_lo * 1.0 or c < min(lows[-60:-1] or [c]):
        status = "暫停:跌破近 60 日最低,還沒買的先停,等 KD 低檔黃金交叉"
    elif above >= 5:
        status = f"考慮改定期定額:已連續 {above} 天收在 20 日均之上(作戰圖第 4 條)"
    elif c < ma5:
        status = "準備:收盤跌破 5 日均,回檔機率上升"
    else:
        status = "等回檔:照計畫等點位"
    lines = [f"狀態 → {status}",
             f"收盤 {c:,.0f}｜5 日均 {ma5:,.0f}（{'上' if c >= ma5 else '下'}）｜20 日均 {ma20:,.0f}（{'上' if c >= ma20 else '下'}，連 {above} 天在上）"]
    if k is not None:
        lines.append(f"KD {k:.1f}/{d:.1f}" + ("｜K 過 80,高檔回落風險升" if k >= 80 else "｜K 低檔 ≤20,止跌訊號" if k <= 20 else ""))
    lines.append(f"目前買回區 {b_lo:,}～{b_hi:,}:上緣離收盤 {(b_hi / c - 1) * 100:+.1f}%,20 日內碰到 {p20(b_hi)[0]}～{p20(b_hi)[1]}%")
    lines.append(f"建議回檔區(這波 {swing_lo:,.0f}→{swing_hi:,.0f} 的 0.5～0.618 回檔){z_lo:,}～{z_hi:,}:上緣 20 日內碰到 {p20(z_hi)[0]}～{p20(z_hi)[1]}%"
                 + ("｜跟目前設定差不多" if abs(z_hi - b_hi) <= 300 else f"｜比目前設定{'高' if z_hi > b_hi else '低'} {abs(z_hi - b_hi):,} 點,要改請跟 Claude 說"))
    if fut and fut.get("net") is not None:
        dn = fut.get("day_net")
        lines.append(f"外資台指期淨 {fut['net']:,} 口" + (f"（{dn:+,}，{'空單減少' if (dn or 0) > 0 else '空單增加'}）" if dn is not None else ""))
    if lights and lights.get("verdict"):
        lines.append(f"總經燈號(盤前):★紅 {lights['key5'][0]} 綠 {lights['key5'][1]} → {lights['verdict']}")
    movable = not status.startswith("暫停") and rng >= swing_lo * 0.05 and z_lo < c   # 自動調整的條件:沒破底、反彈夠大(≥5%)、區間在收盤之下
    return {"status": status, "zone": [z_lo, z_hi], "movable": movable, "swing": [round(swing_lo), round(swing_hi)], "above20": above,
            "ma5": round(ma5), "ma20": round(ma20), "p20_buy_hi": p20(b_hi), "p20_zone_hi": p20(z_hi), "lines": lines}
