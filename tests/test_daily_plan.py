# 每天的策略 / 檢討(chips/scripts/daily_plan.py)
import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "chips", "scripts"))
import daily_plan as P
PLAN = {"stop": 34848, "paused": False, "batches": [{"n": 1, "done": False, "budget": {"00878": 1, "0050": 1}, "target": {"00878": 8, "0050": 3}}],
        "weekly": {"orders": [{"date": "2027-01-05", "00878": 1, "0050": 0}, {"date": "2027-01-12", "00878": 1, "0050": 1}]}}
RULES = {"new_max_wan": 29, "theme_max_wan": 97, "add_loss_pct": 10, "theme": ["00904"], "sell": {"2330": {"lots": 0.3, "floor": 1.5, "near_pct": 5}}}
LATEST = {"index": {"close": 38800}, "derisk": {"active": False}, "kd": {"buy_zone": [36700, 37200]}}
def data(a=6, b=2, tsmc=2150, extra=(), prev=None):
    hs = [{"code": "00878", "lots": a, "price": 28, "cost": 28}, {"code": "0050", "lots": b, "price": 90, "cost": 90}, {"code": "2330", "lots": 2.33, "price": tsmc, "target": 3000, "cost": 1700}, *extra]
    return {"holdings": hs, "history": [{"date": "2027-01-04", "lots": prev or {"00878": 6, "0050": 2, "2330": 2.33}, "costs": {"00904": 44}, "taiex": 38800, "ret": 0, "mv": 5e6}]}
S = lambda day, d, l=LATEST, p=PLAN: "\n".join(P.strategy(day, p, RULES, d, l))
V = lambda day, d, l=LATEST, p=PLAN: "\n".join(P.review(day, p, RULES, d, l))

class DailyPlan(unittest.TestCase):
    def test_idle_day(self): self.assertIn("今天不用動作", S("2027/01/04", data())); self.assertIn("1/5（二） 買 00878 1 張", S("2027-01-04", data()))
    def test_order_day(self): self.assertIn("13:00 買 00878 1 張(約 2.8 萬)", S("2027-01-05", data()))
    def test_extra_and_missed(self):
        self.assertIn("今天不用動作", S("2027-01-05", data(a=7)))                                   # 已先買 → 不用再買
        self.assertIn("00878 2 張、0050 1 張", S("2027-01-12", data()))                             # 上週漏買 → 併進來
    def test_blocked(self):
        for l, p in ((dict(LATEST, derisk={"active": True}), PLAN), (dict(LATEST, index={"close": 34000}), PLAN), (LATEST, dict(PLAN, paused=True))):
            self.assertIn("⛔", S("2027-01-05", data(), l, p)); self.assertNotIn("🛒", S("2027-01-05", data(), l, p)); self.assertNotIn("到價才動", S("2027-01-05", data(), l, p))
    def test_tsmc(self): self.assertIn("離減碼價", S("2027-01-04", data(tsmc=2900))); self.assertIn("賣 0.3 張", S("2027-01-04", data(tsmc=3010)))
    def test_review(self):
        self.assertIn("分批買已完成", V("2027-01-05", data(a=7))); self.assertIn("沒有違反", V("2027-01-05", data(a=7))); self.assertIn("比計畫少 00878 1 張", V("2027-01-05", data())); self.assertIn("比計畫多買 00878 2 張", V("2027-01-05", data(a=9)))
    def test_rules(self):
        t = V("2027-01-05", data(a=7, extra=[{"code": "00996A", "lots": 60, "price": 15, "cost": 15}])); self.assertIn("第一次買 90 萬", t); self.assertIn("第 3 條", t); self.assertNotIn("沒有違反", t)
        t = V("2027-01-05", data(extra=[{"code": "00904", "lots": 10, "price": 38, "cost": 41}], prev={"00878": 6, "0050": 2, "2330": 2.33, "00904": 5})); self.assertIn("不該再加碼", t)
        self.assertIn("共 120 萬", V("2027-01-05", data(extra=[{"code": "00981A", "lots": 60, "price": 20, "cost": 20}])))
        self.assertIn("但今天買了 00878 1 張", V("2027-01-05", data(a=7), dict(LATEST, derisk={"active": True})))
    def test_friday_week(self):
        d = data(a=7); d["history"] = [{"date": "2026-12-31", "lots": {}, "taiex": 38000, "ret": 0, "mv": 5e6}, {"date": "2027-01-08", "lots": {}, "taiex": 38380, "ret": 100000, "mv": 5e6}]
        self.assertIn("總報酬 +10.0 萬(+2.0%)｜大盤 +1.0%", V("2027-01-08", d))

if __name__ == "__main__": unittest.main()
