# -*- coding: utf-8 -*-
"""
taifex_api.py ─ 期交所官方開放資料 API(openapi.taifex.com.tw),給 fetch_all.taifex_post 當備援

2026-12-25 起期交所網站對自動抓取回 403(Cloudflare「Just a moment…」真人驗證),網站上的 CSV 抓不到;
官方 API 是期交所開放給程式介接的,欄位一樣,但有兩個限制:
  - 只給「最近一個交易日」(Put/Call 給約一個月),而且看到的更新時間是隔天早上 06:36 → 盤後當下多半還沒有當天的
  - 沒有台指 VIX;夜盤只有「掛在那個交易日底下、前一晚的那段」,盤前要的那段(日盤之後)沒有
這裡把 API 的 JSON 轉回網站 CSV 的樣子,原本的解析程式不用改。
"""
import csv, io

BASE = "https://openapi.taifex.com.tw/v1/"
INST = "MarketDataOfMajorInstitutionalTradersDetailsOf"
# 網站的下載路徑 → (API 名稱, {CSV 欄名: API 欄名})
MAP = {
    "futContractsDateDown": (INST + "FuturesContractsBytheDate", {
        "日期": "Date", "商品名稱": "ContractCode", "身份別": "Item", "多空交易口數淨額": "TradingVolume(Net)",
        "多方未平倉口數": "OpenInterest(Long)", "空方未平倉口數": "OpenInterest(Short)", "多空未平倉口數淨額": "OpenInterest(Net)"}),
    "callsAndPutsDateDown": (INST + "CallsAndPutsBytheDate", {
        "日期": "Date", "商品名稱": "ContractCode", "買賣權別": "CallPut", "身份別": "Item", "未平倉口數買賣淨額": "OpenInterest(Net)"}),
    "futDataDown": ("DailyMarketReportFut", {
        "交易日期": "Date", "契約": "Contract", "到期月份(週別)": "ContractMonth(Week)", "開盤價": "Open", "最高價": "High", "最低價": "Low",
        "收盤價": "Last", "未沖銷契約數": "OpenInterest", "交易時段": "TradingSession"}),
    "pcRatioDown": ("PutCallRatio", {
        "日期": "Date", "買賣權成交量比率%": "PutCallVolumeRatio%", "買賣權未平倉量比率%": "PutCallOIRatio%"}),
}
_CACHE = {}

def rows_of(name, get, log=print):
    """一支 API 一次執行只抓一次(期貨行情 800 KB,小台 / 微台 / 台指共用)"""
    if name not in _CACHE:
        from common import get_json
        j = get_json(get, BASE + name, tries=3, start="[", log=log, label=f"期交所 API {name[-28:]}")
        _CACHE[name] = [x for x in j if isinstance(x, dict)] if isinstance(j, list) else []
        ds = sorted({str(x.get("Date")) for x in _CACHE[name]})
        log(f"  期交所 API {name[-28:]}:{len(_CACHE[name])} 列,最新 {ds[-1] if ds else '無'}")
    return _CACHE[name]

def csv_text(path, data, get, log=print):
    """網站的查詢(path + 表單)→ 同樣欄名的 CSV 文字;API 沒有那個日期 → 空字串"""
    name, cols = MAP[path]
    a, b = [data.get(k, "").replace("/", "") for k in ("queryStartDate", "queryEndDate")]
    out = [x for x in rows_of(name, get, log) if a <= str(x.get("Date")) <= b]
    if path == "futDataDown": out = [x for x in out if x.get("Contract") == data.get("commodity_id")]
    if path == "callsAndPutsDateDown": out = [x for x in out if x.get("ContractCode") == "臺指選擇權"]     # 網站是用 commodityId=TXO 篩的
    if not out: return ""
    f = io.StringIO(); w = csv.writer(f); w.writerow(cols)
    for x in out:
        d = str(x["Date"])
        w.writerow([f"{d[:4]}/{d[4:6]}/{d[6:]}" if v == "Date" else x.get(v, "") for v in cols.values()])
    return f.getvalue()
