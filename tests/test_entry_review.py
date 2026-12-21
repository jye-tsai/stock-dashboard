# 進場點位檢討(chips/scripts/entry_review.py):2026-12-21 使用者要求每天收盤調整進場點位
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "chips", "scripts"))
import entry_review as E

def series(tail):
    c = [42000 - i * 100 for i in range(60)] + tail          # 一路跌到 36,100,再接 tail
    return [x + 200 for x in c], [x - 200 for x in c], c

class Review(unittest.TestCase):
    def test_rebound_zone_and_wait(self):
        h, l, c = series([36500, 37500, 38500, 39500])
        r = E.review(h, l, c, {"k": 63, "d": 42}, {"buy_lo": 35500, "buy_hi": 36500}, {"net": -104631, "day_net": 2000})
        lo, hi = c[59] - 200, 39500 + 200                     # 波段低 / 高
        self.assertEqual(r["zone"], [E._r100(hi - .618 * (hi - lo)), E._r100(hi - .5 * (hi - lo))])
        self.assertTrue(r["status"].startswith("等回檔"))
        self.assertTrue(any("空單減少" in x for x in r["lines"]))
        self.assertTrue(any("比目前設定高" in x for x in r["lines"]))
    def test_above20_five_days(self):
        h, l, c = series([38000, 39000, 40000, 40500, 41000, 41200])
        self.assertTrue(E.review(h, l, c)["status"].startswith("考慮改定期定額"))
    def test_break_floor(self):
        h, l, c = series([35000])
        self.assertTrue(E.review(h, l, c)["status"].startswith("暫停"))
    def test_below_ma5(self):
        h, l, c = series([37000, 38000, 39000, 38000, 36900])
        self.assertTrue(E.review(h, l, c)["status"].startswith("準備"))
    def test_short(self):
        self.assertIsNone(E.review([1] * 10, [1] * 10, [1] * 10))

    def test_movable(self):
        h, l, c = series([36500, 37500, 38500, 39500])
        self.assertTrue(E.review(h, l, c)["movable"])
        h, l, c = series([35000])
        self.assertFalse(E.review(h, l, c)["movable"])         # 破底不自動調

class ZoneFile(unittest.TestCase):                           # buy_auto:chips/data/buy_zone.json 蓋過 kd_alert.json
    def test_load_cfg(self):
        import json, tempfile, kd as KD
        with tempfile.TemporaryDirectory() as tdir:
            a, z = os.path.join(tdir, "a.json"), os.path.join(tdir, "z.json")
            json.dump({"buy_lo": 35500, "buy_hi": 36500, "buy_auto": True}, open(a, "w"))
            json.dump({"lo": 36700, "hi": 37200}, open(z, "w"))
            cfg = KD.load_cfg(a, z); self.assertEqual((cfg["buy_lo"], cfg["buy_hi"]), (36700, 37200))
            json.dump({"buy_lo": 35500, "buy_hi": 36500, "buy_auto": False}, open(a, "w"))
            cfg = KD.load_cfg(a, z); self.assertEqual((cfg["buy_lo"], cfg["buy_hi"]), (35500, 36500))

if __name__ == "__main__": unittest.main()
