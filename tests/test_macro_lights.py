# 總經燈號(chips/scripts/macro_lights.py):2026-12-20 使用者要求每天追蹤資金面 / 匯率 / 情緒
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "chips", "scripts"))
import macro_lights as M

def q(v, pct=0): return {"ok": True, "value": v, "pct": pct}

class Lights(unittest.TestCase):
    def test_tight(self):
        us = {"us10y": q(5.05), "dxy": q(106.5), "twd": q(33.5), "vix": q(31), "brent": q(91), "jpy": q(150, -1.3)}
        lj = {"date": "2026/12/18", "txf": {"外資": {"net": -104631, "day_net": -2883}}, "inst": {"外資": -200}}
        r = M.lights(us, lj)
        self.assertEqual(r["key5"], [5, 0]); self.assertTrue(r["verdict"].startswith("偏緊"))
        self.assertEqual(r["red"], 8)
        self.assertIn("🔴 外資台指期 -104,631 口（-2,883）", r["lines"])
    def test_loose_and_missing(self):
        us = {"us10y": q(4.3), "dxy": q(101), "twd": q(32.0), "vix": q(15)}
        r = M.lights(us, {"txf": {"外資": {"net": -30000}}})
        self.assertEqual(r["key5"], [0, 5]); self.assertTrue(r["verdict"].startswith("偏鬆"))
        self.assertIn("⚪ 日圓 缺", r["lines"]); self.assertIn("⚪ 外資現貨 缺", r["lines"])
    def test_text_block(self):
        t = M.text_block(M.lights({}, None))
        self.assertIn("【總經燈號】", t); self.assertIn("給 Claude 查新聞補", t)

if __name__ == "__main__": unittest.main()
