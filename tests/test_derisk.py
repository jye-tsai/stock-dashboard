# 減碼警報(chips/scripts/derisk.py):2027-01-01 使用者要求;三燈全亮成立、收盤連 2 天站回月線解除
import glob, json, os, sys, unittest
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "chips", "scripts"))
import derisk as D

def rows(closes, foreign=0, fx=None):
    return [{"date": f"d{i:03d}", "close": c, "amount": 5000, "foreign": foreign, "fx": (fx[i] if fx else 32.0)} for i, c in enumerate(closes)]

UP = [40000 + i * 50 for i in range(30)]; DROP = UP + [40000, 39500]
WEAK = [32.0] * 30 + [32.3, 32.5]

class Derisk(unittest.TestCase):
    def test_quiet(self):
        r = D.evaluate(rows(UP)); self.assertEqual((r["count"], r["active"], r["event"]), (0, False, None)); self.assertIn("0/3", r["head"])
    def test_partial_not_active(self):
        r = D.evaluate(rows(DROP)); self.assertEqual(r["lights"], [True, False, False]); self.assertFalse(r["active"]); self.assertIn("1/3", r["head"])
    def test_on_then_active_then_off(self):
        r = D.evaluate(rows(DROP, -200, WEAK)); self.assertTrue(r["active"]); self.assertEqual(r["event"], "on"); self.assertIn("成立", r["head"])
        r = D.evaluate(rows(DROP + [38900], -200, WEAK + [32.5])); self.assertEqual((r["event"], r["day"]), (None, 2)); self.assertIn("第 2 天", r["head"])
        r = D.evaluate(rows(DROP + [42000], -200, WEAK + [32.5])); self.assertTrue(r["active"])                 # 只站回 1 天不解除
        r = D.evaluate(rows(DROP + [42000, 42100], 0, WEAK + [32.5] * 2)); self.assertFalse(r["active"])
    def test_off_event(self):
        rs = rows(DROP, -200, WEAK) + rows([42000, 42100], 300, [32.5, 32.5])
        r = D.evaluate(rs); self.assertEqual((r["active"], r["event"]), (False, "off")); self.assertIn("解除", r["head"])
    def test_missing_today(self):
        rs = rows(DROP, -200, WEAK); rs[-1]["foreign"] = None; self.assertIsNone(D.evaluate(rs))
        self.assertIsNone(D.evaluate(rows([40000] * 10)))
    def test_2026_q4_replay(self):                                                                              # 真實資料:10/16 成立、12/02 前解除
        R = {}
        for ym in range(202604, 202613):
            with open(os.path.join(ROOT, "chips", "backtest", "raw", f"{ym}.json"), encoding="utf-8") as f: R.update(json.load(f))
        ds = sorted(R); rs = [D.row(dict(R[d], date=d)) for d in ds]; ev = {}
        for i in range(ds.index("2026/10/01"), ds.index("2026/12/31") + 1):
            r = D.evaluate(rs[:i + 1])
            if r and r["event"]: ev[ds[i]] = r["event"]
        self.assertEqual(ev.get("2026/10/16"), "on"); self.assertEqual(list(ev.values())[:2], ["on", "off"])

if __name__ == "__main__": unittest.main()
