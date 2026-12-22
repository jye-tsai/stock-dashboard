"""總經燈號(盤前):把資金面 / 匯率 / 情緒 8 項打成 🔴🟡🟢,寫進 claude.txt【總經燈號】與 LINE「── 總經燈號 ──」。
使用者 2026-12-19/20 要求:追蹤影響資金與股市的因素,配合回檔買回計畫(00878 + 0050)。
門檻在 chips/macro_lights.json。財報、Fed 會議、CPI、政治等無法自動抓的,claude.txt 列成「給 Claude 查新聞」清單。"""
import os, json

HERE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(HERE, "..", "macro_lights.json")
ICON = {"red": "🔴", "yellow": "🟡", "green": "🟢"}
KEY5 = ("us10y", "dxy", "twd", "fut", "vix")          # 跟進場計畫最相關的 5 項
MANUAL = ["CME FedWatch 下次會議升息機率(跟前一天比)", "Fed 會議 / 點陣圖 / 官員談話", "美國 CPI、PPI、PCE、非農(公布日)", "日本央行、台灣央行動向",
          "AI 大廠資本支出、台積電法說與月營收、輝達財報", "地緣政治(台海、中東)、美中關稅與晶片管制、美國國會與預算"]

def load_cfg():
    try:
        with open(CFG_PATH, encoding="utf-8") as f: return json.load(f)
    except Exception: return {}

def lvl_level(v, c):
    if v is None: return None
    if v >= c["red_ge"]: return "red"
    if v <= c["green_le"]: return "green"
    return "yellow"

def lights(us, lj, cfg=None):
    """us = premarket us dict;lj = 前一交易日盤後 latest.json。回傳 {"items":[...], "red":n, "green":n, "verdict":str, "lines":[...]}"""
    cfg = cfg or load_cfg(); us = us or {}; lj = lj or {}; items = []
    def add(key, name, val_txt, level, rule):
        items.append({"key": key, "name": name, "value": val_txt, "level": level, "rule": rule})
    for k, name, unit, nd in (("us10y", "美債10Y", "%", 2), ("dxy", "美元指數", "", 2), ("twd", "美元/台幣", "", 2),
                              ("vix", "VIX", "", 2), ("brent", "布蘭特油", "", 2)):
        q = us.get(k) or {}; c = cfg.get(k)
        v = q.get("value") if q.get("ok") else None
        if not c: continue
        add(k, name, f"{v:.{nd}f}{unit}" if v is not None else "缺", lvl_level(v, c),
            f"≥{c['red_ge']}{unit} 警戒／≤{c['green_le']}{unit} 轉好")
    q = us.get("jpy") or {}; c = cfg.get("jpy")
    if c:
        p = q.get("pct") if q.get("ok") else None
        lv = None if p is None else "red" if p <= c["red_pct_le"] else "yellow" if p <= c["yellow_pct_le"] else "green"
        add("jpy", "日圓", f"{q['value']:.2f}（{p:+.2f}%）" if p is not None else "缺", lv,
            f"美元/日圓單日跌 {abs(c['red_pct_le'])}% 以上＝日圓急升警戒")
    tx = ((lj.get("txf") or {}).get("外資") or {}); c = cfg.get("fut")
    if c:
        v = tx.get("net"); dn = tx.get("day_net")
        lv = None if v is None else "red" if v <= c["red_le"] else "green" if v >= c["green_ge"] else "yellow"
        add("fut", "外資台指期", f"{v:,} 口" + (f"（{dn:+,}）" if dn is not None else "") if v is not None else "缺", lv,
            f"淨空 ≥{abs(c['red_le']):,} 警戒／≤{abs(c['green_ge']):,} 轉好")
    sp = (lj.get("inst") or {}).get("外資"); c = cfg.get("spot")
    if c:
        lv = None if sp is None else "red" if sp <= c["red_le"] else "green" if sp >= c["green_ge"] else "yellow"
        add("spot", "外資現貨", f"{sp:+,.1f} 億" if sp is not None else "缺", lv,
            f"賣超 {abs(c['red_le'])} 億以上警戒／買超 {c['green_ge']} 億以上轉好")
    red = sum(1 for i in items if i["level"] == "red"); green = sum(1 for i in items if i["level"] == "green")
    k5 = [i for i in items if i["key"] in KEY5]
    r5 = sum(1 for i in k5 if i["level"] == "red"); g5 = sum(1 for i in k5 if i["level"] == "green")
    verdict = ("偏緊:大盤較可能回檔到買回區,照①②批準備" if r5 >= 3 else
               "偏鬆:回檔可能等不到,留意改定期定額" if g5 >= 3 else "中性:照計畫等點位")
    lines = [f"{ICON.get(i['level'], '⚪')} {i['name']} {i['value']}" for i in items]
    return {"items": items, "red": red, "green": green, "key5": [r5, g5], "verdict": verdict, "lines": lines,
            "manual": MANUAL, "lj_date": lj.get("date")}

def text_block(r):
    L = ["【總經燈號】(門檻 chips/macro_lights.json;關鍵 5 項:10Y、美元、台幣、外資期貨、VIX)"]
    L += [f"・{ICON.get(i['level'], '⚪')} {i['name']} {i['value']}　({i['rule']})" for i in r["items"]]
    L.append(f"・關鍵 5 項:🔴{r['key5'][0]} 🟢{r['key5'][1]} → {r['verdict']}")
    L.append("・給 Claude 查新聞補(無法自動抓):" + "；".join(r["manual"]))
    return "\n".join(L)
