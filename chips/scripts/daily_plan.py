# -*- coding: utf-8 -*-
"""每天的「策略 → 執行 → 檢討」(使用者 2027-01-02 要求的監控系統)。
盤前 strategy():今天要不要動作;盤中 scripts/alerts.mjs weeklyAlert():週二買單提醒;盤後 review():有沒有照做、有沒有違反 5 條。
只用 chips/entry_plan.json、chips/rules.json、data.json、latest.json,不抓網路。內容含持股,只進 LINE 與終端機,不寫進 repo。
Claude 用:python3 chips/scripts/daily_plan.py pre|post [YYYY-MM-DD]"""
import datetime as dt, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import read_json

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WD = "一二三四五六日"
n0 = lambda x: f"{x:,.0f}"
fl = lambda x: f"{x:.3f}".rstrip("0").rstrip(".")
iso = lambda d: str(d).replace("/", "-")
md = lambda d: f"{int(d[5:7])}/{int(d[8:10])}（{WD[dt.date.fromisoformat(d).weekday()]}）"

def load_cfg():
    from notify import decode_data_json                                # 兩個檔都是混淆格式(含個人金額);看 / 改用 tools/private.mjs
    return tuple(decode_data_json(read_json(os.path.join(ROOT, f), {}) or {}) for f in ("entry_plan.json", "rules.json"))

def held(data): return {h["code"]: h for h in (data.get("holdings") or []) if h.get("code")}
def lots(hs, c): return float((hs.get(c) or {}).get("lots") or 0)

def expected(plan, day):
    """照每週清單,day(含)買完後該持有的張數 = 第 1 批 target − 之後才要買的"""
    b = next((x for x in plan.get("batches") or [] if x.get("n") == 1 and not x.get("done")), None)
    if not b or not b.get("target"): return {}
    later = [o for o in (plan.get("weekly") or {}).get("orders") or [] if o["date"] > day]
    return {c: t - sum(o.get(c, 0) for o in later) for c, t in b["target"].items()}

def need(plan, hs, day):
    return {c: round(t - lots(hs, c), 3) for c, t in expected(plan, day).items() if t - lots(hs, c) >= 0.5}

def txt(nd, hs):
    amt = sum(v * 1000 * float((hs.get(c) or {}).get("price") or 0) for c, v in nd.items())
    return "、".join(f"{c} {fl(v)} 張" for c, v in nd.items()) + (f"(約 {amt / 1e4:.1f} 萬)" if amt else "")

def block(plan, latest):
    """現在不該買的原因;沒有 → None"""
    close = (latest.get("index") or {}).get("close") or 0
    if plan.get("paused") or (close and close < plan.get("stop", 0)): return f"收盤跌破 {n0(plan.get('stop', 0))},計畫暫停買進"
    if (latest.get("derisk") or {}).get("active"): return "減碼警報中,先停止加碼(第 5 條)"
    return None

def next_order(plan, hs, day):
    for o in (plan.get("weekly") or {}).get("orders") or []:
        if o["date"] > day:
            nd = need(plan, hs, o["date"])
            if nd: return o["date"], nd
    return None

def sell_lines(rules, hs):
    out = []
    for c, r in (rules.get("sell") or {}).items():
        h = hs.get(c) or {}; tg, px = float(h.get("target") or 0), float(h.get("price") or 0)
        if not (tg and px) or lots(hs, c) - r["lots"] < r.get("floor", 0) - 0.1: continue
        if px >= tg: out.append(f"🔔 {c} 到減碼價 {n0(tg)}:照策略賣 {r['lots']} 張")
        elif px >= tg * (1 - r.get("near_pct", 5) / 100): out.append(f"👀 {c} 離減碼價 {n0(tg)} 剩 {(tg / px - 1) * 100:.1f}%")
    return out

def strategy(day, plan, rules, data, latest):
    day = iso(day); hs = held(data); why = block(plan, latest); act = sell_lines(rules, hs)
    today = any(o["date"] == day for o in (plan.get("weekly") or {}).get("orders") or [])
    nd = need(plan, hs, day) if today else {}
    if why: act.insert(0, "⛔ " + why + (f";今天原定 {txt(nd, hs)} 先不買" if nd else ""))
    elif nd: act.insert(0, f"🛒 13:00 買 {txt(nd, hs)}")
    L = ["── 📋 今天的策略 ──"] + (act or ["✅ 今天不用動作"])
    hi = ((latest.get("kd") or {}).get("buy_zone") or [0, 0])[1]; rest = need(plan, hs, "9999-12-31")
    if not why and hi and rest: L.append(f"到價才動:大盤 ≤ {n0(hi)} → 第 1 批剩下的一次買完")
    nx = next_order(plan, hs, day)
    if nx and not why and not nd: L.append(f"下一次:{md(nx[0])} 買 {txt(nx[1], hs)}")
    return L

def changes(data, day):
    """今天比前一交易日多 / 少的張數"""
    prev = next((h for h in reversed(data.get("history") or []) if str(h.get("date", "")) < day and isinstance(h.get("lots"), dict)), None)
    if not prev: return {}, {}
    hs = held(data); codes = set(hs) | set(prev["lots"])
    df = {c: lots(hs, c) - float(prev["lots"].get(c) or 0) for c in codes}
    return {c: v for c, v in df.items() if abs(v) > 1e-6}, prev

def check_rules(day, plan, rules, data, latest):
    """5 條裡程式看得出來的:1 上限、2 新標的金額 / 賠錢加碼、3 提醒寫理由、5 警報中加碼。第 4 條(改計畫次數)由 Claude 對話時看"""
    hs = held(data); df, prev = changes(data, day); buys = {c: v for c, v in df.items() if v > 0}; bad, todo = [], []
    core = {c for b in plan.get("batches") or [] for c in b.get("budget") or {}} | set(rules.get("sell") or {})
    theme = [c for c in hs if (c.endswith("A") or c in (rules.get("theme") or [])) and lots(hs, c) > 0]
    tv = sum(lots(hs, c) * float(hs[c].get("price") or 0) / 10 for c in theme)
    if tv > rules.get("theme_max_wan", 1e9): bad.append(f"第 1 條:主動式 + 主題型 ETF 共 {tv:.0f} 萬,超過 {rules['theme_max_wan']} 萬")
    for c, v in buys.items():
        h = hs.get(c) or {}; was = float((prev["lots"] or {}).get(c) or 0)
        if c in core: continue
        amt = v * float(h.get("cost") or h.get("price") or 0) / 10
        if was <= 0:
            if amt > rules.get("new_max_wan", 1e9): bad.append(f"第 2 條:新標的 {c} 第一次買 {amt:.0f} 萬,超過 {rules['new_max_wan']} 萬")
            todo.append(f"第 3 條:{c} 是新標的,請寫下「為什麼買、什麼情況賣」")
        else:
            c0, px = float((prev.get("costs") or {}).get(c) or 0), float(h.get("price") or 0)
            if c0 and px and px <= c0 * (1 - rules.get("add_loss_pct", 10) / 100): bad.append(f"第 2 條:{c} 已賠 {(1 - px / c0) * 100:.0f}%,不該再加碼")
    why = block(plan, latest)
    if buys and why: bad.append(f"{why},但今天買了 " + "、".join(f"{c} {fl(v)} 張" for c, v in buys.items()))
    return bad, todo

def week_line(day, data):
    """每週五:本週總報酬變化 vs 大盤"""
    d = dt.date.fromisoformat(day); mon = (d - dt.timedelta(days=d.weekday())).isoformat()
    H = [h for h in data.get("history") or [] if h.get("taiex") and h.get("ret") is not None]
    a = next((h for h in reversed(H) if h["date"] < mon), None); b = next((h for h in reversed(H) if h["date"] <= day), None)
    if not a or not b or b["date"] < mon: return None
    g = b["ret"] - a["ret"]
    return f"📅 本週:總報酬 {g / 1e4:+.1f} 萬({g / a['mv'] * 100:+.1f}%)｜大盤 {(b['taiex'] / a['taiex'] - 1) * 100:+.1f}%" if a.get("mv") else None

def review(day, plan, rules, data, latest):
    day = iso(day); hs = held(data); why = block(plan, latest); L = ["── 📋 今天的檢討 ──"]
    od = [o["date"] for o in (plan.get("weekly") or {}).get("orders") or []]; done = [x for x in od if x <= day]
    if done:
        nd = need(plan, hs, done[-1]); ex = expected(plan, done[-1]); more = {c: round(lots(hs, c) - t, 3) for c, t in ex.items() if lots(hs, c) - t >= 0.5}
        if nd: L.append((f"⏸ 暫停中,未買 {txt(nd, hs)}" if why else f"❌ 比計畫少 {txt(nd, hs)};已買請更新網站,沒買就併到下一次"))
        elif day in od: L.append("✅ 今天的分批買已完成")
        if more: L.append("⚠ 比計畫多買 " + "、".join(f"{c} {fl(v)} 張" for c, v in more.items()) + ",下次扣掉")
    bad, todo = check_rules(day, plan, rules, data, latest)
    L += ["❌ " + x for x in bad] + ["📝 " + x for x in todo]
    if not bad: L.append("✅ 沒有違反 5 條規則")
    L += sell_lines(rules, hs)
    if dt.date.fromisoformat(day).weekday() == 4:
        w = week_line(day, data)
        if w: L.append(w)
    nx = next_order(plan, hs, day)
    L.append("下一步:" + (f"⛔ {why}" if why else f"{md(nx[0])} 13:00 買 {txt(nx[1], hs)},在那之前不用動" if nx else "沒有排定的買單"))
    return L

def lines_for(phase, day):
    from notify import load_data_json
    plan, rules = load_cfg()
    f = strategy if phase == "pre" else review
    return f(day, plan, rules, load_data_json() or {}, read_json(os.path.join(ROOT, "data", "latest.json"), {}) or {})

if __name__ == "__main__":
    ph = sys.argv[1] if len(sys.argv) > 1 else "pre"
    day = sys.argv[2] if len(sys.argv) > 2 else (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=8)).date().isoformat()
    print("\n".join(lines_for(ph, day)))
