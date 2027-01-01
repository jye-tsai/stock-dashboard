# 進場燈號(chips/scripts/entry_lights.py)與 LINE 停損列
import json, os, sys, unittest
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "chips", "scripts"))
import entry_lights as E

class EntryLights(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        R = {}
        for ym in list(range(202507, 202513)) + list(range(202601, 202613)):
            with open(os.path.join(ROOT, "chips", "backtest", "raw", f"{ym}.json"), encoding="utf-8") as f: R.update(json.load(f))
        cls.rows = [E.row(dict(R[d], date=d)) for d in sorted(R) if d <= "2026/12/31"]; cls.rows = [r for r in cls.rows if r]
    def test_20261231(self):
        r = E.evaluate(self.rows); self.assertEqual(r["lights"], [True, False, False, True, True, True]); self.assertEqual((r["count"], r["cheap"], r["turn"]), (4, 1, 3)); self.assertIn("4/6", r["head"])
    def test_peak_not_cheap(self):
        i = next(k for k, r in enumerate(self.rows) if r["date"] == "2026/10/06"); self.assertEqual(E.evaluate(self.rows[:i + 1])["cheap"], 0)
    def test_missing(self):
        self.assertIsNone(E.evaluate(self.rows[-100:])); self.assertIsNone(E.evaluate(self.rows[:-1] + [dict(self.rows[-1], foreign=None)]))
    def test_stop_lines(self):
        import notify as N
        L = N.stop_lines({"holdings": [{"code": "0050", "name": "元大台灣50", "lots": 2, "price": 90.9, "stop": 81.8, "stopAuto": 81.8},
                                       {"code": "2330", "name": "台積電", "lots": 2, "price": 1590, "stop": 1600}, {"code": "00878", "lots": 0, "price": 28, "stop": 25}]})
        self.assertEqual(len(L), 3); self.assertIn("還差 10.0%", L[1]); self.assertIn("自設", L[2]); self.assertIn("已跌破", L[2])

if __name__ == "__main__": unittest.main()
