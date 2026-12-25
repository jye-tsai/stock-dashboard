# 期交所網站被擋(403 真人驗證頁,2026-12-25 起)→ 改用官方 API;API 還沒有當天 → 先出證交所資料,隔天早上 --fill 補期貨
import os, sys, json, tempfile, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "chips", "scripts")); sys.path.insert(0, HERE)
try:
    import pandas, requests  # noqa: F401
    HAVE = True
except ImportError:
    HAVE = False
import common as C
from chips_fake_net import Resp

A, B = "2026/12/24", "2026/12/28"           # 12/25 休市、26–27 週末;A 已存檔,B 是「今天」
FUT = "MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate"
OPT = "MarketDataOfMajorInstitutionalTradersDetailsOfCallsAndPutsBytheDate"

def api(name, d):
    d = d.replace("/", "")
    if name == FUT:
        return [{"Date": d, "ContractCode": c, "Item": r, "TradingVolume(Net)": "-5", "OpenInterest(Long)": "100", "OpenInterest(Short)": "300", "OpenInterest(Net)": "-200"}
                for c in ("臺股期貨", "小型臺指期貨", "微型臺指期貨", "電子期貨") for r in ("自營商", "投信", "外資及陸資")]
    if name == OPT:
        return [{"Date": d, "ContractCode": c, "CallPut": cp, "Item": r, "OpenInterest(Net)": n}
                for c, k in (("臺指選擇權", 1), ("股票選擇權", 9)) for cp, n in (("CALL", str(50 * k)), ("PUT", str(-7 * k))) for r in ("自營商", "投信", "外資及陸資")]
    if name == "DailyMarketReportFut":
        return [{"Date": d, "Contract": c, "ContractMonth(Week)": m, "Open": "1", "High": "2", "Low": "1", "Last": last, "OpenInterest": oi, "TradingSession": s}
                for c in ("TX", "MTX", "TMF", "MXF") for m, last, oi, s in (("202701", "38306", "1000", "一般"), ("202701", "38162", "-", "盤後"),
                                                                             ("202702", "38438", "500", "一般"), ("202701/202702", "145", "-", "一般"))]
    if name == "PutCallRatio":
        return [{"Date": d, "PutCallVolumeRatio%": "125.24", "PutCallOIRatio%": "59.95"}, {"Date": "20261223", "PutCallVolumeRatio%": "1", "PutCallOIRatio%": "2"}]
    raise AssertionError(name)

@unittest.skipUnless(HAVE, "需要 pandas / requests")
class Blocked(unittest.TestCase):
    def setUp(self):
        import fetch_all as fa, taifex_api
        self.fa, self.posts, self.api_day, self.twse_days = fa, [], A, {A}
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.data = tmp.name
        def post(url, **kw): self.posts.append(url); return Resp("<html><title>Just a moment...</title></html>", 403)
        def get(url, **kw):
            if url.startswith(taifex_api.BASE): return Resp(json.dumps(api(url.rsplit("/", 1)[-1], self.api_day), ensure_ascii=False))
            return Resp("<html>403</html>", 403)                                      # VIX 月檔同一個網站,也被擋
        ok = lambda v: lambda d, *a: v if d in self.twse_days else None
        for p in (mock.patch.object(fa.requests, "post", post), mock.patch.object(fa.requests, "get", get), mock.patch.object(fa, "DATA", self.data),
                  mock.patch.object(fa, "SITE_BLOCKED", False), mock.patch.dict(taifex_api._CACHE, clear=True), mock.patch.dict(fa._VIX_CACHE, clear=True),
                  mock.patch.object(fa, "twse_index", ok({"close": 38000.0, "chg": 10.0, "amount_yi": 5000})),
                  mock.patch.object(fa, "twse_inst", ok({"外資": 1.0, "投信": 1.0, "自營": 1.0, "合計": 3.0})),
                  mock.patch.object(fa, "twse_margin", ok(6000.0)), mock.patch.object(fa, "fx_for", lambda d: {}),
                  mock.patch.object(C.time, "sleep", lambda s: None),
                  mock.patch.object(fa, "tw_now", lambda: fa.dt.datetime(2026, 12, 28, 15, 30))):
            p.start(); self.addCleanup(p.stop)
    def save(self, t):
        for n in (t["date"].replace("/", ""), "latest"):
            with open(os.path.join(self.data, n + ".json"), "w", encoding="utf-8") as f: json.dump(t, f, ensure_ascii=False)
    def full_day(self):
        return self.fa.collect(A, self.fa.taifex_fut(A))

    def test_api_same_shape_as_site(self):
        t = self.full_day()
        self.assertEqual(t["txf"]["外資"], {"long": 100, "short": 300, "net": -200, "day_net": -5})
        self.assertEqual(t["mtx_retail"]["market_oi"], 1500)
        self.assertEqual(t["opt"]["外資"], {"call": 50, "put": -7})                    # 只算臺指選擇權,不混到股票選擇權
        self.assertEqual(t["pc"], {"volume_ratio_pct": 125.24, "oi_ratio_pct": 59.95})
        self.assertEqual(t["tx"], {"contract": "202701", "close": 38306.0, "night_close": 38162.0})
        self.assertEqual(t["missing"], [])
    def test_site_tried_once(self):
        self.full_day(); self.assertEqual(len(self.posts), 1)
    def test_date_not_in_api(self):                                                    # 不能拿 12/24 的當今天
        self.assertIsNone(self.fa.taifex_fut(B))
        self.assertIsNone(self.fa.taifex_pc(B)); self.assertIsNone(self.fa.taifex_tx_close(B))

    def test_today_from_twse_first(self):
        self.save(self.full_day()); self.twse_days.add(B)
        day, df = self.fa.latest_trading_day(); self.assertEqual(day, B)
        t = self.fa.collect(day, df)
        self.assertEqual(t["index"]["close"], 38000.0)
        self.assertEqual(set(t["missing"]), self.fa.FUT_MISS)
        self.assertEqual(self.fa.prev_trading_day(B)[0], A)
        self.save(t); self.assertTrue(self.fa.futures_missing())
        self.fa.taifex_api._CACHE.clear(); self.api_day = B                              # 隔天早上 API 更新
        with mock.patch.object(self.fa, "tw_now", lambda: self.fa.dt.datetime(2026, 12, 29, 6, 40)):
            day, df = self.fa.latest_trading_day()
        self.assertEqual(day, B); t = self.fa.collect(day, df); self.assertEqual(t["missing"], [])
        self.save(t); self.assertFalse(self.fa.futures_missing())
    def test_twse_not_ready_falls_back(self):                                          # 證交所也還沒出 → 退回前一天,跟以前一樣
        self.save(self.full_day())
        self.assertEqual(self.fa.latest_trading_day()[0], A)
    def test_good_saved_day_not_overwritten(self):                                     # 半夜補融資那班:API 還停在更早的日子,不能把存好的期貨洗掉
        t = self.full_day(); t["vix"] = 37.88; self.save(t)
        self.fa.taifex_api._CACHE.clear(); self.api_day = "2026/12/23"
        day, df = self.fa.latest_trading_day(); self.assertEqual(day, A)
        n = self.fa.collect(day, df)
        self.assertEqual((n["txf"], n["opt"], n["vix"], n["missing"]), (t["txf"], t["opt"], 37.88, []))
    def test_saved_margin_patched(self):                                               # 沿用的融資,隔天抓到真值要寫回存檔
        self.save({"date": A, "margin": 1.0, "margin_note": "沿用", "missing": ["margin", "opt"]})
        self.fa.patch_saved_margin({"date": A, "margin": 6000.0})
        t = C.read_json(os.path.join(self.data, "20261224.json"))
        self.assertEqual(t, {"date": A, "margin": 6000.0, "missing": ["opt"]})
    def test_fill_skips_when_complete(self):
        self.save(self.full_day())
        with mock.patch.object(sys, "argv", ["x", "--fill"]), mock.patch.object(self.fa, "latest_trading_day", side_effect=AssertionError): self.fa.main()

if __name__ == "__main__": unittest.main()
