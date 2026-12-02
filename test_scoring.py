"""Hand-calculated cases (amber 2 N, red 4 N, weights 40/30/30). Run: python -m unittest -v"""
import unittest
from scoring import DEFAULT_CONFIG as C, score_attempt

def A(**k):
    d = dict(peak_tip_N=1.0, peak_gum_N=1.0, time_over_amber_ms=0, lever_ms=0, duration_ms=20000, outcome="success")
    d.update(k); return d

class T(unittest.TestCase):
    def check(self, a, f, ang, t, tot):
        r = score_attempt(a, C)
        self.assertEqual((r["force_score"], r["angle_score"], r["time_score"], r["total_score"]), (f, ang, t, tot))
    def test_perfect(self): self.check(A(), 100, 100, 100, 100)
    # peak 3 N -> 50; 5 s of 20 s over amber -> 75; force 62.5; lever 2 s -> 90; total 25+27+30 = 82
    def test_mixed(self): self.check(A(peak_tip_N=3, time_over_amber_ms=5000, lever_ms=2000), 62.5, 90, 100, 82)
    # 27.5 s -> 75; total 40+30+22.5 = 92.5
    def test_time_partial(self): self.check(A(duration_ms=27500), 100, 100, 75, 92.5)
    # 45 s -> 25; total 40+30+7.5 = 77.5
    def test_time_long(self): self.check(A(duration_ms=45000), 100, 100, 25, 77.5)
    def test_fail_cap(self): self.check(A(outcome="fail"), 100, 100, 100, 60)
    def test_worst(self): self.check(A(peak_gum_N=5, time_over_amber_ms=70000, lever_ms=70000, duration_ms=70000), 0, 0, 0, 0)
    def test_gum_counts(self): self.check(A(peak_gum_N=4), 50, 100, 100, 80)  # force 0.5*0+0.5*100=50; 20+30+30
if __name__ == "__main__": unittest.main()
