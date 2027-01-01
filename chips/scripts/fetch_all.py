# -*- coding: utf-8 -*-
"""
fetch_all.py ─ 台股盤後籌碼一鍵抓取（期交所＋證交所＋永豐PDF）
產出：
  data/YYYYMMDD.json        當日完整數據（含前一交易日對照）
  data/latest.json          同上（最新一份）
  data/index.json           歷史日期清單
  data/series.json          近 20 日精簡資料(20 日走勢圖用,省得頁面抓 20 個完整日檔)
  data/YYYYMMDD_claude.txt  貼給 Claude 的純文字數據表
  data/YYYYMMDD_spf_*.png   永豐 籌碼快訊／盤後快訊 轉圖
用法：python scripts/fetch_all.py [YYYY/MM/DD]
      python scripts/fetch_all.py --fill      最新一份缺期貨欄位才重抓(盤前那班先跑)
"""
import sys, os, io, re, json, time, math, bisect, datetime as dt
import requests, pandas as pd
from urllib.parse import urljoin
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 刻意用 import *:backtest.py 透過 fa.build_describe / fa.POS_SPEC / fa.realized_vol… 取用 panghu 的東西,改成逐一 import 會讓回測壞掉
from panghu import *                                             # 胖虎指標純計算:v2 對照 / v4 描述 / 位置百分位 / 一句話總結
from panghu import _close, _amt, _pct, _mean, _lvl, _fmt, _run   # import * 不帶底線名稱,補上
import taifex_api
from common import tw_now, read_json, write_json, write_text, get_json, shrink_png, decode, read_csv_text, col, parse_tx   # 共用小工具(見 common.py)

TAIFEX = "https://www.taifex.com.tw/cht/3/"
TWSE   = "https://www.twse.com.tw/rwd/zh/"
SPF_LIST = "https://www.spf.com.tw/sinopacSPF/research/list.do?id=1709f20d3ff00000d8e2039e8984ed51"
VIX_URL = "https://www.taifex.com.tw/file/taifex/Dailydownload/vix/log2data/"   # + YYYYMMnew.txt
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
     "Referer": "https://www.taifex.com.tw/cht/3/futContractsDate"}
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
os.makedirs(DATA, exist_ok=True)
ROLES = ["自營商", "投信", "外資"]
def role_of(x):
    x = str(x).strip()
    if x.startswith("自營"): return "自營商"
    if x.startswith("投信"): return "投信"
    if x.startswith("外資"): return "外資"
    return None
LOG = []
def log(s): LOG.append(s); print(s)

# ─────────────── 工具 ───────────────
def num(x, default=0):
    if x is None: return default
    s = str(x).replace(",", "").replace("+", "").strip()
    if s in ("", "-", "--", "nan", "None"): return default
    try:
        f = float(s); return int(f) if f == int(f) and "." not in s else f
    except ValueError: return default

def ymd(d): return d.replace("/", "")

# 期交所偶爾很慢(2026-10-30 16:40 futContractsDateDown 讀取逾時 30 秒,整班失敗):逾時 / 連線錯 / 5xx 等一下重試,共 3 次
# 2026-12-25 起網站回 403 真人驗證頁 → 不硬闖,這次執行改用期交所官方 API(taifex_api.py);每次執行先試一次網站,解除了會自動用回網站
SITE_BLOCKED = False
class ApiResp:
    status_code = 200
    def __init__(self, text): self.content = text.encode("utf-8")

def taifex_post(path, data, tries=3, wait=8):
    global SITE_BLOCKED
    if SITE_BLOCKED: return ApiResp(taifex_api.csv_text(path, data, requests.get, log))
    for a in range(tries):
        try:
            r = requests.post(TAIFEX + path, data=data, headers=H, timeout=45)
            if r.status_code in (403, 429):
                log(f"  期交所網站擋自動抓取(HTTP {r.status_code}),改用期交所官方 API(當天資料多半隔天早上才有;沒有 VIX)")
                SITE_BLOCKED = True
                return ApiResp(taifex_api.csv_text(path, data, requests.get, log))
            if r.status_code < 500: return r
            why = f"HTTP {r.status_code}"
        except (requests.Timeout, requests.ConnectionError) as e:
            why = e.__class__.__name__
            if a == tries - 1: raise
        log(f"  期交所 {path}:{why},第 {a + 1}/{tries} 次,{wait * (a + 1)} 秒後重試")
        time.sleep(wait * (a + 1))
    return r

# ─────────────── 期交所：三大法人期貨 OI ───────────────
def taifex_fut(date):
    r = taifex_post("futContractsDateDown", {"queryStartDate": date, "queryEndDate": date, "commodityId": ""})
    txt = decode(r.content)
    if "商品名稱" not in txt:
        # 休市日正常也沒有「商品名稱」;但回的是網頁(被擋 / 維護)就要看得出來(2026-12-25 整班失敗,紀錄只有一句「找不到近期資料」)
        if not SITE_BLOCKED: log(f"  期交所 {date} 沒有資料:HTTP {r.status_code} {' '.join(txt.split())[:80]!r}")
        return None
    df = read_csv_text(txt)
    return df if not df.empty else None

def fut_oi(df, name):
    sub = df[df["商品名稱"].astype(str).str.strip().str.replace("台", "臺") == name]
    out = {}
    for _, r in sub.iterrows():
        role = role_of(r["身份別"])
        if role:
            out[role] = {"long": num(r["多方未平倉口數"]), "short": num(r["空方未平倉口數"]),
                         "net": num(r["多空未平倉口數淨額"]), "day_net": num(r["多空交易口數淨額"])}
    return out

def fut_ready(df):
    """期交所盤後三大法人未平倉約 15:00 才算好;在那之前查得到當天的列,但多空未平倉全是 0 → 視為尚未公布"""
    try:
        o = fut_oi(df, "臺股期貨")
        return any(((v.get("long") or 0) + (v.get("short") or 0)) > 0 for v in o.values())
    except Exception: return False

# ─────────────── 期交所：全市場 OI（小台／微台 → 散戶多空比） ───────────────
def taifex_market_oi(date, code):
    r = taifex_post("futDataDown", {"down_type": "1", "commodity_id": code, "queryStartDate": date, "queryEndDate": date})
    txt = decode(r.content)
    if "未沖銷" not in txt: log(f"  {code} 全市場OI：回應非預期（前 80 字）{txt[:80]!r}"); return None
    df = read_csv_text(txt, dtype=str)
    col_oi = col(df, "未沖銷")
    col_sess = [c for c in df.columns if "交易時段" in c]
    sub = df
    if col_sess:
        sub = df[df[col_sess[0]].astype(str).str.contains("一般")]
        if sub.empty: sub = df[~df[col_sess[0]].astype(str).str.contains("盤後")]
        if sub.empty: sub = df
    vals = pd.to_numeric(sub[col_oi].astype(str).str.replace(",", "").str.strip(), errors="coerce").fillna(0)
    total = int(vals.sum())
    if total == 0:
        log(f"  {code} 全市場OI=0；欄位 {df.columns.tolist()}；列數 {len(df)}；時段值 {df[col_sess[0]].unique()[:4].tolist() if col_sess else '-'}；OI樣本 {df[col_oi].head(3).tolist()}")
        return None
    log(f"  {code} 全市場OI {total:,}（{len(sub)} 列；欄 {col_oi}）")
    return total

def taifex_tx_close(date):
    """臺股期貨近月：一般時段收盤、盤後（夜盤）收盤(解析在 common.parse_tx,盤前的夜盤也用同一支)"""
    r = taifex_post("futDataDown", {"down_type": "1", "commodity_id": "TX", "queryStartDate": date, "queryEndDate": date})
    txt = decode(r.content)
    if "收盤價" not in txt: log("  TX 收盤：CSV 無收盤價欄"); return None
    x = parse_tx(txt)
    return {"contract": x["contract"], "close": x["day_close"], "night_close": x["night_close"]} if x else None

def retail_ratio(market_oi, inst):
    """永豐口徑：散戶多單＝全市場OI−三大法人多單；散戶空單＝全市場OI−三大法人空單；比＝(多−空)/全市場OI"""
    if not market_oi or not inst: return None
    il = sum(v["long"] for v in inst.values()); is_ = sum(v["short"] for v in inst.values())
    rl, rs = market_oi - il, market_oi - is_
    return {"market_oi": market_oi, "retail_long": rl, "retail_short": rs,
            "retail_net": rl - rs, "ratio_pct": round((rl - rs) / market_oi * 100, 2)}

# ─────────────── 期交所：選擇權 買賣權分計（外資買/賣權淨OI） ───────────────
def taifex_opt(date):
    r = taifex_post("callsAndPutsDateDown", {"queryStartDate": date, "queryEndDate": date, "commodityId": "TXO"})
    txt = decode(r.content)
    if "身份別" not in txt: log("  選擇權：CSV 無身份別欄"); return None
    df = read_csv_text(txt)
    c_role = col(df, "身份")
    c_cp   = next((c for c in df.columns if "權別" in c or "買賣權" in c), None) or col(df, "權別")
    c_net  = col(df, "未平倉", "淨額", "口數")
    df[c_role] = df[c_role].ffill(); df[c_cp] = df[c_cp].ffill()      # CSV 合併儲存格會留空 → 往下補
    out = {}
    for _, r in df.iterrows():
        role = role_of(r[c_role])
        if not role: continue
        cp_raw = str(r[c_cp]).strip().upper()
        cp = "call" if ("買" in cp_raw or "CALL" in cp_raw) else "put" if ("賣" in cp_raw or "PUT" in cp_raw) else None
        if cp: out.setdefault(role, {})[cp] = num(r[c_net])
    if "外資" in out and ("call" not in out["外資"] or "put" not in out["外資"]):
        log(f"  選擇權：外資僅抓到 {list(out['外資'])}；權別欄值範例 {df[c_cp].dropna().unique()[:4].tolist()}")
    return out

# ─────────────── 期交所：P/C ratio ───────────────
def taifex_pc(date):
    r = taifex_post("pcRatioDown", {"queryStartDate": date, "queryEndDate": date})
    txt = decode(r.content)
    if "買賣權" not in txt: log(f"  P/C：回應非預期（前 80 字）{txt[:80]!r}"); return None
    df = read_csv_text(txt, dtype=str)
    c_date, c_vol, c_oi = col(df, "日期"), col(df, "成交量比率"), col(df, "未平倉量比率")
    def f(v):
        m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", "")); return float(m.group()) if m else None
    rows = df[df[c_date].astype(str).str.strip() == date]
    if rows.empty: rows = df.dropna(subset=[c_oi])
    if rows.empty: log(f"  P/C：無資料列，原始前 2 列 {df.head(2).values.tolist()}"); return None
    row = rows.iloc[0]
    return {"volume_ratio_pct": f(row[c_vol]), "oi_ratio_pct": f(row[c_oi])}

# ─────────────── 期交所：台指VIX（盡力而為，失敗以永豐為準） ───────────────
_VIX_CACHE = {}
def taifex_vix(date):
    """臺指選擇權波動率指數（台版 VIX）當日收盤值。
    來源：期交所「前 3 個月每日收盤之臺指選擇權波動率指數」的月檔（big5、tab 分隔），
          https://www.taifex.com.tw/file/taifex/Dailydownload/vix/log2data/YYYYMMnew.txt
          欄位：交易日期 / 時間 / 波動率指數 / 收盤前 1 分鐘平均；只留近 3 個月，更早的月份抓不到會回 None。
    同一個月的檔只抓一次（回補 20 天最多打 2 支）。值與永豐快訊「VIX 指標」一致。"""
    tag = ymd(date); ym = tag[:6]
    if ym not in _VIX_CACHE:
        m = {}
        try:
            r = requests.get(VIX_URL + ym + "new.txt", headers=H, timeout=30)
            for ln in r.content.decode("big5", "replace").splitlines():
                c = [x.strip() for x in ln.split("\t") if x.strip()]
                if len(c) >= 3 and c[0].isdigit() and len(c[0]) == 8:
                    try: m[c[0]] = float(c[2])
                    except ValueError: pass
            if not m: log(f"  VIX：{ym} 月檔沒有可解析的資料列")
        except Exception as e:
            log(f"  VIX 抓取失敗（{e.__class__.__name__}: {e}）")
        _VIX_CACHE[ym] = m
    return _VIX_CACHE[ym].get(tag)

# ─────────────── 證交所：加權指數／成交金額 ───────────────
def twse_index(date, tries=3):
    # 證交所短時間連打(今日 + 前一交易日各一次)會回空白 / HTML → get_json 等一下重試,最多 tries 次
    j = get_json(requests.get, TWSE + "afterTrading/FMTQIK", params={"date": ymd(date), "response": "json"}, headers=H,
                 tries=tries, log=log, label=f"加權指數 {date}")
    if j is None: return None
    if j.get("stat") != "OK": return None
    y, m, d = date.split("/"); roc = f"{int(y)-1911}/{m}/{d}"
    for row in j["data"]:   # 日期, 成交股數, 成交金額, 成交筆數, 加權指數, 漲跌點數
        if row[0].strip() == roc:
            return {"close": num(row[4]), "chg": num(row[5]), "amount_yi": round(num(row[2]) / 1e8)}
    return None

# ─────────────── 證交所：三大法人買賣超（億） ───────────────
def twse_inst(date):
    j = get_json(requests.get, TWSE + "fund/BFI82U", params={"dayDate": ymd(date), "type": "day", "response": "json"}, headers=H,
                 log=log, label=f"三大法人 {date}")
    if not j or j.get("stat") != "OK": return None
    out = {}
    for row in j["data"]:
        name, net = row[0], num(row[3]) / 1e8
        if name.startswith("自營商"): out["自營"] = round(out.get("自營", 0) + net, 2)
        elif name.startswith("投信"): out["投信"] = round(net, 2)
        elif name.startswith("外資"): out["外資"] = round(out.get("外資", 0) + net, 2)
        elif name.startswith("合計"): out["合計"] = round(net, 2)
    return out

# ─────────────── 證交所：融資餘額（億） ───────────────
def twse_margin(date):
    j = get_json(requests.get, TWSE + "marginTrading/MI_MARGN", params={"date": ymd(date), "selectType": "MS", "response": "json"}, headers=H,
                 log=log, label=f"融資 {date}")
    if j is None: return None
    log(f"  融資 keys：{list(j.keys())[:8]}")
    if j.get("stat") != "OK": log(f"  融資：證交所回 {j.get('stat')}"); return None
    rows = j.get("creditList") or []
    for tb in j.get("tables", []):
        rows += tb.get("data", []) or []
    for row in rows:
        if "融資金額" in str(row[0]):
            return round(num(row[-1]) / 1e5, 1)   # 最後一欄＝今日餘額（仟元→億）
    log("  融資：找不到「融資金額」列"); return None

# ─────────────── 永豐 PDF → PNG ───────────────
def spf_fetch(date):
    out = {}
    try:
        from bs4 import BeautifulSoup
        try: import pymupdf as fitz
        except ImportError: import fitz
        ua = {"User-Agent": H["User-Agent"]}
        html = requests.get(SPF_LIST, headers=ua, timeout=30).text
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.select("a[href$='.pdf']"):
            title = a.get_text(strip=True)
            if title not in ("台指期籌碼快訊", "台指期盤後快訊"): continue
            m = re.search(r"\d{4}/\d{2}/\d{2}", a.parent.get_text(" "))
            if not m or m.group(0) != date: continue
            url = urljoin("https://www.spf.com.tw/", a["href"])       # 相對路徑補成完整網址
            pdf = requests.get(url, headers=ua, timeout=60).content
            doc = fitz.open(stream=pdf, filetype="pdf")
            tag = "chips" if "籌碼" in title else "post"
            pngs = []
            max_pages = 1 if tag == "chips" else 2       # 籌碼快訊 1 頁；盤後快訊只留前 2 頁
            for i, page in enumerate(doc):
                if i >= max_pages: break
                fn = f"{ymd(date)}_spf_{tag}_p{i+1}.png"
                page.get_pixmap(dpi=170).save(os.path.join(DATA, fn)); shrink_png(os.path.join(DATA, fn)); pngs.append(fn)   # 256 色,小約 6 成
            out[title] = pngs
        if not out: log(f"  永豐：{date} 尚未上傳")
    except Exception as e:
        log(f"  永豐抓取失敗（{e.__class__.__name__}: {e}），略過")
    return out

# ─────────────── 清舊圖 ───────────────
def cleanup_pngs(tag, keep):
    """刪掉：(1) 當日不在 spf 清單裡的 png（舊版曾把盤後快訊轉出 30 頁）；(2) 30 天前的 png（json 留著）。
    當日 spf 一張都沒抓到（永豐尚未上傳／抓失敗）就不碰當日的圖，避免把上一班抓好的刪掉。"""
    cutoff = (tw_now() - dt.timedelta(days=30)).strftime("%Y%m%d")
    removed = []
    for fn in os.listdir(DATA):
        if not fn.endswith(".png"): continue
        day = fn[:8]
        stale_today = day == tag and keep and fn not in keep
        too_old = day.isdigit() and day < cutoff
        if stale_today or too_old:
            os.remove(os.path.join(DATA, fn)); removed.append(fn)
    if removed: log(f"  清掉 {len(removed)} 張舊圖：{', '.join(removed[:5])}{'…' if len(removed) > 5 else ''}")

# ─────────────── 交易日搜尋 ───────────────
def prev_trading_day(date):
    d = dt.datetime.strptime(date, "%Y/%m/%d")
    for _ in range(12):
        d -= dt.timedelta(days=1)
        if d.weekday() >= 5: continue
        s = d.strftime("%Y/%m/%d"); df = taifex_fut(s)
        if df is not None and fut_ready(df): return s, df
        if SITE_BLOCKED and os.path.exists(os.path.join(DATA, f"{ymd(s)}.json")): return s, no_futures()   # API 只給最近一天,更早的看存檔
    return None, None

def no_futures(): return pd.DataFrame(columns=["商品名稱", "身份別"])
def twse_ready(date): return bool(twse_index(date) and twse_inst(date))

FUT_KEYS = ("mtx_retail", "tmf_retail", "opt", "pc", "tx", "basis", "vix")
FUT_MISS = {"mtx_retail", "tmf_retail", "opt", "pc", "txf.外資"}
def fill_futures_from_saved(out):
    """網站被擋時:這天之前存過的期貨欄位(還沒被擋時抓的、或 API 昨天給的)比現在抓到的多 → 沿用,不要拿缺的蓋掉好的"""
    if not SITE_BLOCKED: return
    old = read_json(os.path.join(DATA, f"{ymd(out['date'])}.json")) or {}
    kept = [k for k in FUT_KEYS if out.get(k) is None and old.get(k) is not None]
    kept += [k for k in ("txf", "mtx", "tmf") if not out.get(k) and old.get(k)]
    for k in kept: out[k] = old[k]
    if kept: log(f"  {out['date']} 沿用已存檔的:{'、'.join(kept)}")

def futures_missing():
    """最新一份存檔缺期貨欄位嗎(盤後先出證交所資料的那天)→ 盤前那班用 --fill 補"""
    return bool(FUT_MISS & set((read_json(os.path.join(DATA, "latest.json")) or {}).get("missing") or []))

def closed_and_saved():
    """今天休市、而且最近一份資料已經存過 → 回原因(抓不到也沒東西要補,不算失敗);否則回 ""。"""
    from market_calendar import check
    closed, why = check(save=False)
    return why if closed and os.path.exists(os.path.join(DATA, "latest.json")) else ""

def latest_trading_day():
    d = tw_now()
    for _ in range(12):
        s = d.strftime("%Y/%m/%d")
        if d.weekday() < 5:
            df = taifex_fut(s)
            if df is not None and fut_ready(df): return s, df
            if SITE_BLOCKED and twse_ready(s):
                log(f"  {s} 期交所 API 還沒有這天的資料:先用證交所的指數 / 法人出當天的檔,期貨欄位標缺,隔天早上補")
                return s, no_futures()
            if df is not None: log(f"  {s} 期交所三大法人尚未算好(未平倉全為 0),改用前一交易日")
        d -= dt.timedelta(days=1)
    return None, None

# ─────────────── 主流程 ───────────────
def collect(date, df):
    out = {"date": date}
    out["txf"] = fut_oi(df, "臺股期貨"); out["mtx"] = fut_oi(df, "小型臺指期貨"); out["tmf"] = fut_oi(df, "微型臺指期貨")
    for key, code in (("mtx", "MTX"), ("tmf", "TMF")):
        try:
            moi = taifex_market_oi(date, code)
            if not out[key]: log(f"  {code} 三大法人列為空（商品名稱比對失敗？CSV 商品名：{df['商品名稱'].astype(str).str.strip().unique()[:6].tolist()}）")
            out[key + "_retail"] = retail_ratio(moi, out[key])
        except Exception as e: log(f"  {code} 全市場OI 失敗：{e}"); out[key + "_retail"] = None
    for k, f in (("opt", taifex_opt), ("pc", taifex_pc), ("index", twse_index), ("inst", twse_inst), ("margin", twse_margin)):
        try: out[k] = f(date)
        except Exception as e: log(f"  {k} 失敗：{e}"); out[k] = None
    out["vix"] = taifex_vix(date)
    out["fx"] = fx_for(date)                       # 美元兌台幣 / 美元指數(胖虎指標用)
    try:
        out["tx"] = taifex_tx_close(date)
        if out["tx"] and out.get("index") and out["tx"].get("close"):
            out["basis"] = round(out["tx"]["close"] - out["index"]["close"], 2)
    except Exception as e: log(f"  TX 收盤失敗：{e}"); out["tx"] = None
    fill_futures_from_saved(out)
    missing = [k for k in ("opt", "pc", "index", "inst", "margin", "mtx_retail", "tmf_retail") if out.get(k) is None]
    if "外資" not in out["txf"]: missing.append("txf.外資")
    if missing:
        log(f"  {date} 缺：{', '.join(missing)}")
        print(f"::warning title=欄位缺漏 {date}::{', '.join(missing)}")
    out["missing"] = missing
    return out

def fill_index_from_saved(t):
    """加權指數抓不到時,退回讀已存檔的 data/{tag}.json(前一交易日通常前一天就存好了;16:40 重跑時當日也有 15:40 的檔),
    免得前收是空的、漲跌 % 變問號。檔裡也沒有就維持 None。"""
    if t.get("index"): return
    old = (read_json(os.path.join(DATA, f"{ymd(t['date'])}.json")) or {}).get("index")
    if old and old.get("close"):
        t["index"] = old
        if "index" in t.get("missing", []): t["missing"].remove("index")
        if (t.get("tx") or {}).get("close"): t["basis"] = round(t["tx"]["close"] - old["close"], 2)   # collect 當時沒指數算不出基差,補算
        log(f"  {t['date']} 加權指數改用已存檔的值(收盤 {old['close']:,})")

def s(n): return f"{n:+,}" if isinstance(n, int) else ("—" if n is None else str(n))

def claude_text(t, p):
    L = []; ix = t.get("index") or {}; pix = p.get("index") or {}
    L.append(f"【台股盤後數據】{t['date']}（前一交易日 {p['date']}）")
    L.append(claude_news_instruction("post", t["date"]))             # 提醒 Claude 先上網查時事(數據裡沒有新聞)
    if ix:
        chg_pct = (ix["chg"] / pix["close"] * 100) if pix.get("close") else None
        pc = f"{chg_pct:+.2f}%" if chg_pct is not None else "—"
        L.append(f"加權指數 {ix['close']:,}  {ix['chg']:+,}（自算 {pc}，分母前收 {pix.get('close','?')}）  成交 {ix['amount_yi']:,} 億")
    if t.get("inst"):
        i = t["inst"]; L.append(f"三大法人 {i.get('合計',0):+.2f} 億｜外資 {i.get('外資',0):+.2f}｜投信 {i.get('投信',0):+.2f}｜自營 {i.get('自營',0):+.2f}")
    if t.get("margin") is not None:
        L.append(f"融資餘額 {t['margin']:,} 億（證交所口徑，含 ETF；" + (t['margin_note'] if t.get("margin_note") else f"前值 {p.get('margin','—')}") + "）")
    if t.get("tx") and t["tx"].get("close"):
        b = t.get("basis")   # 盤後早班跑時證交所指數可能還沒公布 → basis 是 None,不能直接格式化
        bs = f"（{'正' if b >= 0 else '逆'}價差 {b:+,.0f}）" if b is not None else "（價差 —,加權指數尚未公布）"
        # tx.night_close 是期交所同日期的「盤後」列 = 這天日盤之前那一晚的夜盤(期交所把夜盤算在下一交易日),所以標「前一晚」
        L.append(f"台指期近月收 {t['tx']['close']:,.0f}" + bs + (f"　前一晚夜盤收 {t['tx']['night_close']:,.0f}" if t['tx'].get('night_close') else ""))
    L.append("── 臺股期貨 未平倉（前→今）──")
    for role in ROLES:
        a, b = t["txf"].get(role), p["txf"].get(role)
        if a and b:
            L.append(f"{role}：多 {b['long']:,}→{a['long']:,}（{s(a['long']-b['long'])}）  空 {b['short']:,}→{a['short']:,}（{s(a['short']-b['short'])}）  淨 {b['net']:,}→{a['net']:,}（{s(a['net']-b['net'])}）")
    if t.get("opt") and p.get("opt") and "外資" in t["opt"]:
        a, b = t["opt"]["外資"], p["opt"].get("外資", {})
        L.append(f"外資買權淨OI {b.get('call','—')}→{a.get('call')}（{s(a.get('call',0)-b.get('call',0))}）  賣權淨OI {b.get('put','—')}→{a.get('put')}（{s(a.get('put',0)-b.get('put',0))}）")
    for key, name in (("mtx_retail", "小台"), ("tmf_retail", "微台")):
        a, b = t.get(key), p.get(key)
        if a and b:
            L.append(f"{name}散戶多空比 {b['ratio_pct']:+.2f}% → {a['ratio_pct']:+.2f}%（散戶淨 {b['retail_net']:+,}→{a['retail_net']:+,}；全市場OI {a['market_oi']:,}）")
    if t.get("pc") and p.get("pc"):
        L.append(f"全市場 Put/Call（OI）{p['pc']['oi_ratio_pct']}% → {t['pc']['oi_ratio_pct']}%")
    if t.get("vix") is not None: L.append(f"台指VIX {p.get('vix','—')} → {t['vix']}")
    if t.get("spf"): L.append("永豐 PDF 已轉圖：" + "、".join(fn for v in t["spf"].values() for fn in v))
    L.append("資料：期交所（OI/選擇權/PC）＋證交所（指數/法人/融資）＋永豐（對照）；多空比為自算（永豐口徑）")
    if LOG: L.append("── 抓取日誌 ──"); L += LOG
    return "\n".join(L)

# ─────────────── 價量 / 籌碼衍生解讀 ───────────────
# 只用已經在收的欄位(加權收盤 / 漲跌 / 成交金額 / 融資餘額 / 外資現貨 / 基差)算,不加新來源。
# 結果存進當日 json 的 insight,前端「今日解讀」卡與 LINE 訊息共用一份,不各算各的。
def recent_days(n, skip_tag):
    """由舊到新讀「skip_tag 之前」最近 n 天已存檔的當日 json;讀不到就跳過。
    只取比當天早的日子:回補舊日子時 index 裡有之後的日期,不排除會偷看未來(每天盤後跑時當天就是最新一天,不受影響)"""
    out = []
    for tag in load_index():                       # index.json 是新到舊
        if tag >= skip_tag: continue
        x = read_json(os.path.join(DATA, f"{tag}.json"))
        if x is None: continue
        out.append(x)
        if len(out) >= n: break
    return list(reversed(out))


def build_insight(t, p, hist):
    out = {}; L = []
    ix = t.get("index") or {}
    amt, chg, close = _amt(t), ix.get("chg"), ix.get("close")

    amts = [a for a in (_amt(h) for h in hist) if a]
    if amt and len(amts) >= 5:                                     # ① 量能水位:今日量 vs 近 N 日均量
        avg = sum(amts) / len(amts); r = amt / avg * 100
        lvl = "爆量" if r >= 150 else "放量" if r >= 120 else "縮量" if r <= 80 else "正常量"
        out["volume"] = {"amount": amt, "avg": round(avg), "ratio_pct": round(r, 1), "days": len(amts), "level": lvl}
        L.append(f"量能 {lvl}:{amt:,} 億,為近 {len(amts)} 日均量 {round(avg):,} 億的 {r:.0f}%")

    pamt = _amt(p)
    if amt and pamt and chg is not None:                           # ② 價量配合四象限
        up, more = chg > 0, amt > pamt
        label = "漲+放量" if up and more else "漲+縮量" if up else "跌+放量" if more else "跌+縮量"
        note = {"漲+放量": "量價配合,買盤跟上", "漲+縮量": "價量背離,追價意願低",
                "跌+放量": "賣壓宣洩,留意恐慌", "跌+縮量": "殺盤縮手,可能止穩"}[label]
        out["pv"] = {"label": label, "note": note, "amount_chg_pct": round((amt / pamt - 1) * 100, 1)}
        L.append(f"價量 {label}:{note}(量較前日 {(amt / pamt - 1) * 100:+.1f}%)")

    seq = hist + [t]
    # ③ 融資 vs 指數(近 5 個交易日)。證交所融資收盤後才出,15:40 / 16:40 兩班通常拿不到 → collect 會沿用前日值並留 margin_note;
    #    那種情況這行不算,免得拿昨天的數字掛「5 日」標籤產生假訊號(21:30 那班補到真值後自然會回來)。
    if len(seq) >= 6 and close and not t.get("margin_note"):
        base = seq[-6]; m0, m1, c0 = base.get("margin"), t.get("margin"), _close(base)
        if m0 and m1 and c0:
            dm, dc = (m1 - m0) / m0 * 100, (close / c0 - 1) * 100
            sig = ("籌碼乾淨:指數漲、融資降" if dc > 0 and dm < 0 else
                   "散戶追價:指數漲、融資也增" if dc > 0 else
                   "套牢加碼:指數跌、融資反增" if dm > 0 else "融資退場:指數跌、融資也降")
            out["margin"] = {"days": 5, "index_pct": round(dc, 2), "margin_pct": round(dm, 2), "signal": sig}
            L.append(f"融資 5 日:{sig}(指數 {dc:+.2f}%、融資 {dm:+.2f}%)")

    fs = [((h.get("inst") or {}).get("外資")) for h in seq]         # ④ 外資現貨連買 / 連賣 + 同期指數
    if fs and fs[-1] is not None:
        run, s = 0, 1 if fs[-1] > 0 else -1 if fs[-1] < 0 else 0
        if s:
            for v in reversed(fs):
                if v is None or (v > 0) != (s > 0) or v == 0: break
                run += 1
        if run >= 2:
            c0 = _close(seq[-run - 1]) if len(seq) > run else None
            dc = (close / c0 - 1) * 100 if c0 and close else None
            word = "連買" if s > 0 else "連賣"
            diverge = dc is not None and ((s > 0 and dc < 0) or (s < 0 and dc > 0))
            out["foreign"] = {"run": run, "side": word, "index_pct": None if dc is None else round(dc, 2), "diverge": diverge}
            L.append(f"外資現貨{word} {run} 日" + (f",同期指數 {dc:+.2f}%" if dc is not None else "") + (" ← 背離,留意對作" if diverge else ""))

    vx = t.get("vix"); vs = [h.get("vix") for h in hist if h.get("vix")]
    if vx and len(vs) >= 5:                                        # ⑥ VIX 水位(近 N 日均與區間)
        avg = sum(vs) / len(vs); hi, lo = max(vs), min(vs)
        lvl = "偏高・恐慌升溫" if vx >= avg * 1.2 else "偏低・波動鈍化" if vx <= avg * 0.8 else "中性"
        out["vix"] = {"now": vx, "avg": round(avg, 2), "hi": hi, "lo": lo, "level": lvl}
        L.append(f"VIX {vx}（{lvl}）：近 {len(vs)} 日均 {avg:.1f}、區間 {lo}～{hi}")

    bs = [h.get("basis") for h in hist[-5:] if h.get("basis") is not None]
    if t.get("basis") is not None and len(bs) >= 3:                # ⑤ 基差 vs 近 5 日均
        avg = sum(bs) / len(bs); now = t["basis"]
        sig = "正價差走闊,期貨偏多" if now > avg and now > 0 else "逆價差擴大,避險轉空" if now < avg and now < 0 else "價差收斂"
        out["basis"] = {"now": now, "avg5": round(avg, 2), "signal": sig}
        L.append(f"基差 {now:+.0f}(近 5 日均 {avg:+.0f}):{sig}")

    out["lines"] = L
    return out

# ─────────────── 匯率(Yahoo):美元兌台幣 TWD=X、美元指數 DX-Y.NYB ───────────────
# 一次抓 3 個月日線快取起來(回補 20 天也只打 2 支);Yahoo 日線用 UTC 日期,台北盤後看到的是最近一個已收盤的美國交易日,
# 拿來判斷方向足夠。某些日子 close 會是 null(Yahoo 常態),取「該日(含)以前最後一筆有值」。
FX_SYMS = {"usdtwd": "TWD=X", "dxy": "DX-Y.NYB"}
FX_RANGE = "3mo"                                   # 回測(backtest.py)會改成 2y
_FX_CACHE = {}
def _fx_series(sym):
    if sym in _FX_CACHE: return _FX_CACHE[sym]
    m = {}
    try:
        r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}", params={"interval": "1d", "range": FX_RANGE},
                         headers={"User-Agent": H["User-Agent"], "Accept": "application/json"}, timeout=30)
        res = r.json()["chart"]["result"][0]
        for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
            if c: m[dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y/%m/%d")] = round(float(c), 4)
        if not m: log(f"  匯率 {sym}:Yahoo 回傳沒有可用收盤")
    except Exception as e: log(f"  匯率 {sym} 抓取失敗({e.__class__.__name__}: {e})")
    _FX_CACHE[sym] = m
    return m

def fx_for(date):
    out = {}
    for k, sym in FX_SYMS.items():
        m = _fx_series(sym); ds = sorted(d for d in m if d <= date)
        if ds: out[k] = m[ds[-1]]; out[k + "_date"] = ds[-1]
    return out or None

# ─────────────── 胖虎指標 v4:盤後要抓的歷史(加權月表、匯率日線、外資期貨 60 日) ───────────────
# 指標本身的計算(build_describe / 位置百分位 / 一句話總結)在 panghu.py,這裡只負責把資料抓齊再呼叫。
_IH = {}
def _month_index(y, m, tries=3):
    """證交所每日市場成交資訊月表 → {日期: (加權收盤, 成交金額億)};同一次執行快取(抓成功才快取)。
    證交所對連續請求會擋:失敗就等一下重試,最多 tries 次;每支之間間隔 1.2 秒。"""
    key = (y, m)
    if _IH.get(key): return _IH[key]
    out = {}
    j = get_json(requests.get, TWSE + "afterTrading/FMTQIK", params={"date": f"{y}{m:02d}01", "response": "json"}, headers=H,
                 tries=tries, wait=3, log=log, label=f"加權月表 {y}/{m:02d}")
    if j and j.get("stat") == "OK":
        for row in j.get("data") or []:
            yy, mm, dd = row[0].strip().split("/")
            out[f"{int(yy) + 1911}/{mm}/{dd}"] = (num(row[4]), round(num(row[2]) / 1e8))
    elif j: log(f"  加權月表 {y}/{m:02d}:證交所回 {j.get('stat')}")
    if out: _IH[key] = out
    time.sleep(1.2)
    return out

def index_history(date, n=130):
    """date(含)之前最近 n 個交易日:(收盤 list, 成交金額 list, 日期 list),由舊到新。
    中間只要有一個月抓不到,就回傳空的(寧可不寫趨勢,也不要跳過缺的月份、算出錯位的均線)。
    當月例外:月初第一個交易日月表可能還沒更新,當月空的允許(describe_live 會補上當天)。"""
    y, m = int(date[:4]), int(date[5:7]); got = {}
    for k in range(12):
        mt = _month_index(y, m)
        if not mt and not (k == 0 and int(date[8:10]) <= 5):
            log(f"  加權月表 {y}/{m:02d} 抓不到,趨勢與超跌判斷今天不寫(避免均線錯位)")
            return [], [], []
        got.update(mt)
        if len([d for d in got if d <= date]) >= n: break
        m -= 1
        if m == 0: y, m = y - 1, 12
    ds = sorted(d for d in got if d <= date)[-n:]
    return [got[d][0] for d in ds], [got[d][1] for d in ds], ds

# ─────────────── 大盤日 KD 與反彈滿足區提醒(chips/kd_alert.json) ───────────────
_OH = {}
def _month_ohlc(y, m, tries=3):
    """證交所「發行量加權股價指數歷史資料」月表 → {日期: (最高, 最低, 收盤)};抓成功才快取。"""
    key = (y, m)
    if _OH.get(key): return _OH[key]
    out = {}
    j = get_json(requests.get, TWSE + "TAIEX/MI_5MINS_HIST", params={"date": f"{y}{m:02d}01", "response": "json"}, headers=H,
                 tries=tries, wait=3, log=log, label=f"加權高低月表 {y}/{m:02d}")
    if j and j.get("stat") == "OK":
        for row in j.get("data") or []:                            # 日期, 開盤, 最高, 最低, 收盤
            yy, mm, dd = row[0].strip().split("/")
            hi, lo, cl = num(row[2]), num(row[3]), num(row[4])
            if hi and lo and cl: out[f"{int(yy) + 1911}/{mm}/{dd}"] = (hi, lo, cl)
    elif j: log(f"  加權高低月表 {y}/{m:02d}:證交所回 {j.get('stat')}")
    if out: _OH[key] = out
    time.sleep(1.2)
    return out

def kd_live(t, months=4):
    """當天的大盤日 KD 與反彈提醒狀態;月表沒更新到當天、或中間缺月份 → 回 None(寧可不寫,也不拿舊資料當今天)。"""
    import kd as KD
    cfg = KD.load_cfg(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "kd_alert.json"))
    if not cfg.get("enabled", True): return None
    date = t["date"]; y, m = int(date[:4]), int(date[5:7]); got = {}
    for k in range(months):
        mt = _month_ohlc(y, m)
        if not mt:
            log(f"  加權高低月表 {y}/{m:02d} 抓不到,今天不算 KD"); return None
        got.update(mt); m -= 1
        if m == 0: y, m = y - 1, 12
    ds = sorted(d for d in got if d <= date)
    if not ds or ds[-1] != date:
        log(f"  加權高低月表還沒更新到 {date}(最新 {ds[-1] if ds else '無'}),今天先不算 KD,後續班次再補"); return None
    hs, ls, cs = [got[d][0] for d in ds], [got[d][1] for d in ds], [got[d][2] for d in ds]
    r = KD.evaluate(hs, ls, cs, cfg)
    if r:
        r["high"], r["low"] = got[date][0], got[date][1]
        try: r["prob"] = KD.rebound_prob(hs, ls, cs, cfg)          # 反彈目標機率表(每天盤後重算)
        except Exception as e: log(f"  反彈機率計算失敗:{e.__class__.__name__}: {e}")
        try:                                                       # 明天收盤到多少 KD 會交叉(盤前 / 盤中提醒用)
            nx = KD.next_cross(r["k_raw"], r["d_raw"], max(hs[-8:]), min(ls[-8:]))
            r["next"] = dict(nx, h8=max(hs[-8:]), l8=min(ls[-8:]), low_k=cfg["low_k"],
                             low=min(r["k_raw"], r["d_raw"]) <= cfg["low_k"])
            r["text"] += f";下一交易日收盤{'≥' if nx['type'] == 'golden' else '≤'} {nx['close']:,} 會{'黃金' if nx['type'] == 'golden' else '死亡'}交叉"
        except Exception as e: log(f"  KD 交叉價計算失敗:{e.__class__.__name__}: {e}")
        try:                                                       # 進場點位檢討(2026-12-21 使用者要求每天收盤調整進場點位;只給建議)
            from entry_review import review
            pm = read_json(os.path.join(DATA, "premarket_latest.json")) or {}
            r["entry"] = review(hs, ls, cs, r, cfg, (t.get("txf") or {}).get("外資"),
                                pm.get("lights") if pm.get("date") == date else None)
            en = r["entry"]
            if cfg.get("buy_auto") and en and en.get("movable"):     # 使用者 2026-12-21:「每天調整」→ 自動寫入,明天起提醒④用新區間
                old = [cfg["buy_lo"], cfg["buy_hi"]]; new = en["zone"]
                with open(KD.BUY_ZONE_FILE, "w", encoding="utf-8") as f:
                    json.dump({"date": date, "lo": new[0], "hi": new[1], "prev": old, "swing": en.get("swing"),
                               "rule": "這波反彈(近 60 日最低→之後最高)0.5～0.618 回檔"}, f, ensure_ascii=False, indent=1)
                en["lines"].insert(1, f"買回區自動調整:{old[0]:,}～{old[1]:,} → {new[0]:,}～{new[1]:,}(下一交易日起生效)" if old != new else f"買回區維持 {new[0]:,}～{new[1]:,}")
                en["auto"] = {"from": old, "to": new}
        except Exception as e: log(f"  進場點位檢討失敗:{e.__class__.__name__}: {e}")
    return r

def derisk_live(t, months=9):
    """減碼警報(chips/scripts/derisk.py)"""
    import derisk as DR
    return _replay(t, DR, months)

def entry_lights_live(t, months=16):
    """進場燈號(chips/scripts/entry_lights.py);一年高要 250 個交易日,往回抓 16 個月"""
    import entry_lights as EL
    return _replay(t, EL, months)

def _replay(t, DR, months):
    """歷史 = 回測原始資料 + 每日存檔(較新,蓋過),最後一列是今天"""
    cfg = DR.load_cfg()
    if not cfg.get("enabled", True): return None
    date = t["date"]; got = {}; y, m = int(date[:4]), int(date[5:7])
    for _ in range(months):
        for d, x in (read_json(os.path.join(DATA, "..", "backtest", "raw", f"{y}{m:02d}.json")) or {}).items():
            r = DR.row(dict(x, date=d))
            if r and d < date: got[d] = r
        m -= 1
        if m == 0: y, m = y - 1, 12
    for x in recent_days(60, ymd(date)):
        r = DR.row(x)
        if r: got[x["date"]] = r
    today = DR.row(t)
    if not today: return None
    return DR.evaluate([got[d] for d in sorted(got)] + [today], cfg)

def fx_history(date, n=40):
    """date(含)之前最近 n 筆匯率日線(Yahoo),由舊到新"""
    out = {}
    for k, sym in FX_SYMS.items():
        mp = _fx_series(sym); ds = sorted(d for d in mp if d <= date)[-n:]
        out[k] = [mp[d] for d in ds]
    return out

def recent_fut_nets(date, n):
    """date 之前最近 n 個交易日的外資台指期淨未平倉 {日期: 口}:回測原始資料(每個交易日晚上更新)+ 每日存檔(較新,蓋過)"""
    got = {}
    y, m = int(date[:4]), int(date[5:7])
    for _ in range(4):                                             # 往回 4 個月的回測原始資料
        for d, x in (read_json(os.path.join(DATA, "..", "backtest", "raw", f"{y}{m:02d}.json")) or {}).items():
            fu = (x.get("txf") or {}).get("外資") or {}
            if d < date and (fu.get("long") or 0) + (fu.get("short") or 0) > 0: got[d] = fu["net"]
        m -= 1
        if m == 0: y, m = y - 1, 12
    for x in recent_days(n, ymd(date)):
        fu = (x.get("txf") or {}).get("外資") or {}
        if (fu.get("long") or 0) + (fu.get("short") or 0) > 0: got[x["date"]] = fu["net"]
    return dict(sorted(got.items())[-n:])

def describe_live(t, p, hist, cfg):
    """每天盤後用:加權收盤從證交所月表往回抓 130 天、匯率用 Yahoo 日線;極端事件附 events.json 的歷史"""
    closes, amts, ds = index_history(t["date"], 130)
    ix = t.get("index") or {}
    if closes and ix.get("close") and ds[-1] != t["date"]:           # 月表還沒更新到當天 → 補上當日(月表抓不齊時不補,整段留空)
        closes.append(ix["close"]); amts.append(ix.get("amount_yi") or 0)
    dist = load_dist()
    pg = build_describe(t, p, hist, cfg, closes, amts, fx_history(t["date"]), load_events_history(), dist)
    try:
        h60 = sorted(recent_fut_nets(t["date"], 60).values())
        ca = next((a for a in pg.get("aspects") or [] if a["k"] == "chips"), None)
        if ca and len(h60) >= 40 and (pg.get("data") or {}).get("fut_net") is not None:
            m = h60[len(h60) // 2]; pg["data"]["fut_net_med60"] = m
            ca["lines"].append(f"水位對照:近 {len(h60)} 日淨部位中位數 淨{'空' if m < 0 else '多'} {abs(m):,} 口(外資 3 年來多單大砍、空單大增,只看水位會失真)")
    except Exception as e: log(f"  外資期貨 60 日對照失敗:{e.__class__.__name__}: {e}")
    try: attach_position(pg, t, dist)
    except Exception as e: log(f"  位置百分位計算失敗:{e.__class__.__name__}: {e}")
    return pg

# ─────────────── 收尾 / 寫檔(單日與回補共用) ───────────────
DERIVED = ("prev", "log", "claude_text", "insight", "panghu", "prev_summary", "generated_at", "spf", "story", "kd", "derisk", "entry_lights")
def raw_fields(x):
    """只留 collect() 抓到的原始欄位(拿掉衍生 / 疊加的欄位)"""
    return {k: v for k, v in x.items() if k not in DERIVED}

def load_saved_day(date):
    """已存檔且完整的那天(missing 是空的,融資也是真值)→ 回原始欄位,不用再打一輪期交所 / 證交所;否則 None 照舊重抓。
    盤後每班都要「前一交易日」對照,原本每次整套重抓(約 10 個請求,一半打證交所,容易被擋)。"""
    x = read_json(os.path.join(DATA, f"{ymd(date)}.json"))
    if not x or x.get("date") != date or x.get("missing") or x.get("margin_note"): return None
    return raw_fields(x)
def patch_saved_margin(p):
    """前一交易日存檔的融資是沿用值(21:30 那班沒補到)→ 這次重抓到真值就寫回去。以前只拿來當對照沒存,2026/10/30 等 5 天的走勢圖一直是假的平線"""
    path = os.path.join(DATA, f"{ymd(p['date'])}.json"); old = read_json(path)
    if not old or not old.get("margin_note") or p.get("margin") is None: return
    old["margin"] = p["margin"]; old.pop("margin_note")
    old["missing"] = [k for k in old.get("missing") or [] if k != "margin"]
    write_json(path, old, indent=1); log(f"  {p['date']} 融資補回真值 {p['margin']:,} 億")

def finish_day(t, p):
    """補上依賴前一日的欄位:融資沿用、prev、claude_text、昨日摘要。"""
    if t.get("margin") is None and p.get("margin") is not None:
        t["margin"] = p["margin"]; t["margin_note"] = f"證交所尚未公布，沿用 {p['date']} 值"; log("  融資：" + t["margin_note"])
    # 前一日只留 collect() 抓到的原始欄位:回補時 p 是已經寫過的前一天,若整份塞進去會連它的 prev 一起帶著,一天疊一天(曾疊到 18 層、檔案 400 KB)
    t["prev"] = raw_fields(p)
    t["log"] = LOG
    hist = recent_days(20, ymd(t["date"]))
    try: t["insight"] = build_insight(t, p, hist)
    except Exception as e: log(f"  解讀計算失敗:{e.__class__.__name__}: {e}")
    try: t["panghu"] = describe_live(t, p, hist, load_panghu_cfg())      # v4 描述型(v2 評分版 build_panghu 只留給回測當對照)
    except Exception as e: log(f"  胖虎指標計算失敗:{e.__class__.__name__}: {e}")
    try:                                                                  # 說書人(chips/story.json 可切奇幻 / 修仙 / 隨機 / 關閉;只包裝上面的真實數字)
        from storyteller import world_for, chips_story
        w = world_for(t["date"])
        if w: t["story"] = {"world": w, "lines": chips_story(t, w)}
    except Exception as e: log(f"  說書人失敗(不影響數據):{e.__class__.__name__}: {e}")
    try:                                                                  # 大盤日 KD 與反彈滿足區提醒(門檻在 chips/kd_alert.json)
        kdr = kd_live(t)
        if kdr: t["kd"] = kdr
    except Exception as e: log(f"  KD 計算失敗(不影響數據):{e.__class__.__name__}: {e}")
    try:                                                                  # 減碼警報(使用者 2027-01-01;門檻在 chips/derisk.json)
        dr = derisk_live(t)
        if dr: t["derisk"] = dr
    except Exception as e: log(f"  減碼警報計算失敗(不影響數據):{e.__class__.__name__}: {e}")
    try:                                                                  # 進場燈號(使用者 2027-01-01;門檻在 chips/entry_lights.json)
        el = entry_lights_live(t)
        if el: t["entry_lights"] = el
    except Exception as e: log(f"  進場燈號計算失敗(不影響數據):{e.__class__.__name__}: {e}")
    t["generated_at"] = tw_now().isoformat(timespec="seconds")
    t["claude_text"] = claude_text(t, p)
    if t.get("derisk"): t["claude_text"] += "\n【減碼警報】(三燈全亮才成立;歷史約 2/3 是假警報,只用來減少大跌傷害)\n" + "\n".join("・" + x for x in t["derisk"]["lines"])
    if t.get("entry_lights"): t["claude_text"] += "\n【進場燈號】(看便宜程度與賣壓,不是見底預測)\n" + "\n".join("・" + x for x in t["entry_lights"]["lines"])
    if t.get("kd"):
        t["claude_text"] += "\n【KD 追蹤】" + t["kd"]["text"] + ("\n" + t["kd"]["alert"] if t["kd"].get("alert") else ";提醒條件未成立")
        if (t["kd"].get("prob") or {}).get("lines"):
            t["claude_text"] += "\n【反彈目標機率】(隨機漫步模型,只看距離與波動,不是預測)\n" + "\n".join("・" + x for x in t["kd"]["prob"]["lines"])
        if (t["kd"].get("entry") or {}).get("lines"):
            t["claude_text"] += "\n【進場點位檢討】(只給建議,不自動改 kd_alert.json;回覆時跟前一天比、問使用者要不要調)\n" + "\n".join("・" + x for x in t["kd"]["entry"]["lines"])
    if (t.get("insight") or {}).get("lines"):
        t["claude_text"] += "\n【價量 / 籌碼解讀】\n" + "\n".join("・" + x for x in t["insight"]["lines"])
    pg = t.get("panghu") or {}
    if pg.get("version") == 4 and pg.get("aspects"):
        t["claude_text"] += "\n【胖虎指標・現況描述】" + (("\n" + pg["headline"]) if pg.get("headline") else "") + "".join(f"\n・{a['name']} {a['label']}:" + ";".join(a["lines"]) for a in pg["aspects"])
        if pg.get("position"):
            t["claude_text"] += "\n・歷史位置:" + "、".join(f"{x['name']} {x['text']} 第 {x['p']} 百分位({x['band']})" for x in pg["position"])
        for e in pg.get("events") or []:
            t["claude_text"] += f"\n⚠ 極端事件 {e['name']}({e['text']},近 10 日第 {e['day']} 次):{e.get('history_text', '')}"
    prev_file = os.path.join(DATA, f"{ymd(p['date'])}.json")     # 給「複製給 Claude」用的昨日摘要（前 4 行）
    pj = read_json(prev_file)
    if pj: t["prev_summary"] = "\n".join((pj.get("claude_text") or "").splitlines()[:4])

def load_index():
    return read_json(os.path.join(DATA, "index.json"), [])

def save_index(idx):
    idx = sorted(set(idx), reverse=True)[:250]
    write_text(os.path.join(DATA, "index.json"), json.dumps(idx, indent=0))
    write_series(idx)

SERIES_N = 20
def slim_day(t):
    """20 日走勢圖用的精簡欄位(頁面 SPARKS / renderCharts 讀哪些就留哪些;新增圖表要一起加)"""
    def g(*k):
        o = t
        for x in k: o = o.get(x) if isinstance(o, dict) else None
        return o
    return {"tag": ymd(t["date"]), "date": t["date"],
            "index": {k: (t.get("index") or {}).get(k) for k in ("close", "chg", "amount_yi")},
            "inst": t.get("inst"), "margin": t.get("margin"), "vix": t.get("vix"), "basis": t.get("basis"),
            "mtx_retail": {"ratio_pct": g("mtx_retail", "ratio_pct")}, "tmf_retail": {"ratio_pct": g("tmf_retail", "ratio_pct")},
            "pc": {"oi_ratio_pct": g("pc", "oi_ratio_pct")}, "txf": {"外資": {"net": g("txf", "外資", "net")}},
            "panghu": {"data": {"gap60": g("panghu", "data", "gap60"), "ma60": g("panghu", "data", "ma60")}}}

def write_series(idx):
    """data/series.json:近 SERIES_N 個交易日的精簡資料(由舊到新),籌碼站開頁只抓這一支,不用抓 20 個完整日檔"""
    out = []
    for tag in sorted(idx)[-SERIES_N:]:
        x = read_json(os.path.join(DATA, f"{tag}.json"))
        if x is not None: out.append(slim_day(x))
    write_json(os.path.join(DATA, "series.json"), out, separators=(",", ":"))

def write_day(t, idx, latest):
    tag = ymd(t["date"])
    write_json(os.path.join(DATA, f"{tag}.json"), t, indent=1)          # 原子寫入:寫到一半被中斷也不會留半截檔
    write_text(os.path.join(DATA, f"{tag}_claude.txt"), t["claude_text"])
    if latest: write_json(os.path.join(DATA, "latest.json"), t, indent=1)
    if tag not in idx: idx.append(tag)

# ─────────────── 回補 ───────────────
def backfill(n, start=None, force=False):
    """往回補 n 個交易日（20 日走勢圖用）。從 start（YYYY/MM/DD）或最近交易日往前找 n+1 個有期交所資料的日子，
    每日 collect 一次；已有 {tag}.json 的日子略過（不覆蓋當日含永豐圖的正式檔）。永豐 PDF 只有當日，回補不抓；不動 latest.json。"""
    if start:
        today, df = start, taifex_fut(start)
    else:
        today, df = latest_trading_day()
    if df is None: sys.exit("回補：找不到起始交易日")
    days = [(today, df)]
    while len(days) < n + 1:
        d, f = prev_trading_day(days[-1][0])
        if d is None: break
        days.append((d, f)); time.sleep(0.5)
    log(f"回補 {len(days) - 1} 個交易日：{days[-1][0]}（僅當前一日）… {today}")
    cols = []
    for d, f in days:
        log(f"— {d}"); cols.append(collect(d, f)); time.sleep(1)
    idx = load_index(); written = []
    for i in range(len(cols) - 2, -1, -1):                     # 由舊到新，昨日摘要才接得上
        t, p = cols[i], cols[i + 1]; tag = ymd(t["date"])
        old_path = os.path.join(DATA, f"{tag}.json")
        if os.path.exists(old_path):
            if not force: log(f"  {tag} 已存在，略過"); continue
            old = read_json(old_path) or {}                        # --force 重寫時保留當日已抓到的永豐圖清單(回補不抓 PDF)
            if old.get("spf"): t["spf"] = old["spf"]
        fill_index_from_saved(t); fill_index_from_saved(p)
        finish_day(t, p); write_day(t, idx, latest=False); save_index(idx); written.append(tag)   # 每天寫完就存 index,下一天的解讀才讀得到前面幾天
    save_index(idx)
    print(f"\n回補完成：寫入 {len(written)} 天 {written[:1]}…{written[-1:] if written else ''}；略過 {len(cols) - 1 - len(written)} 天")

# ─────────────── 主流程 ───────────────
def main():
    argv = sys.argv[1:]
    n_back = 0                                    # python fetch_all.py [YYYY/MM/DD] --backfill 20 [--force]
    if "--backfill" in argv:
        k = argv.index("--backfill"); n_back = 20
        if k + 1 < len(argv) and argv[k + 1].isdigit(): n_back = int(argv[k + 1]); del argv[k + 1]   # 數字是 --backfill 的值，不是日期
        del argv[k]
    arg = [a for a in argv if not a.startswith("--")]
    if "--fill" in argv and not futures_missing(): print("最新一份沒有缺期貨資料,不用補"); return
    if n_back: return backfill(n_back, arg[0] if arg else None, "--force" in argv)   # --force：連已存在的日子也重寫(補 VIX / 解讀)
    if arg:
        today = arg[0]; df_t = taifex_fut(today)
        if df_t is None or not fut_ready(df_t): sys.exit(f"{today} 期交所尚無資料或三大法人尚未算好")
    else:
        today, df_t = latest_trading_day()
        if df_t is None:
            why = closed_and_saved()
            if why: print(f"今天休市({why}),期交所抓不到近期資料;沿用已存的 latest.json,不算失敗"); return
            sys.exit("找不到近期資料")
    prev, df_p = prev_trading_day(today)
    log(f"今日 {today}｜前一交易日 {prev}")
    t = collect(today, df_t)
    p = load_saved_day(prev)                       # 前一交易日已存檔且完整 → 直接用,不重打期交所 / 證交所
    if p: log(f"  前一交易日 {prev}:用已存檔資料")
    else:
        p = collect(prev, df_p); patch_saved_margin(p)
    fill_index_from_saved(t); fill_index_from_saved(p)
    t["spf"] = spf_fetch(today)
    cleanup_pngs(ymd(today), {fn for v in t["spf"].values() for fn in v})
    finish_day(t, p)
    idx = load_index(); write_day(t, idx, latest=True); save_index(idx)
    print("\n" + t["claude_text"])

if __name__ == "__main__":
    main()
