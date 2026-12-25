"""Paired comparison of two fresh-seed evals: python fresh_compare.py A B (names of neural_full_eval_<name>.json)."""
import json, os, sys
import numpy as np
R = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "league_results")
a, b = (json.load(open(os.path.join(R, f"neural_full_eval_{n}.json"))) for n in sys.argv[1:3])
A, B = a["per_game"], b["per_game"]
assert all(x[:3] == y[:3] for x, y in zip(A, B))
n = min(len(A), len(B))
wa, wb = np.array([x[3] for x in A[:n]]), np.array([x[3] for x in B[:n]])
ma, mb = np.array([x[4] for x in A[:n]]), np.array([x[4] for x in B[:n]])
print(f"{sys.argv[2]}: win {wb.mean():.3f} margin {mb.mean():+.0f} | {sys.argv[1]}: win {wa.mean():.3f} margin {ma.mean():+.0f} | "
      f"diff win {(wb - wa).mean():+.3f} +- {(wb - wa).std() / np.sqrt(n):.3f}, margin {(mb - ma).mean():+.0f} +- {(mb - ma).std() / np.sqrt(n):.0f}")
for t in sorted(set(x[1] for x in A[:n])):
    i = [k for k, x in enumerate(A[:n]) if x[1] == t]
    print(f"  {t:38s} {sys.argv[2]} {wb[i].mean():.2f} {mb[i].mean():+6.0f} | {sys.argv[1]} {wa[i].mean():.2f} {ma[i].mean():+6.0f}")
if len(A[0]) > 6:                                   # (by difficulty, and the originals' table by difficulty)
    ra, rb = np.array([x[5] for x in A[:n]]), np.array([x[5] for x in B[:n]])
    for d in sorted(set(x[6] for x in A[:n])):
        for orig in (False, True):
            i = [k for k, x in enumerate(A[:n]) if x[6] == d and (not orig or x[1] == "original,original,original")]
            if not i:
                continue
            dw = wb[i] - wa[i]
            print(f"  {d:10s} {'originals' if orig else 'all':9s} n {len(i):4d}  {sys.argv[2]} {wb[i].mean():.3f} {mb[i].mean():+6.0f} r{rb[i].mean():.2f}"
                  f" | {sys.argv[1]} {wa[i].mean():.3f} {ma[i].mean():+6.0f} r{ra[i].mean():.2f} | diff win {dw.mean():+.3f} +- {dw.std() / np.sqrt(len(i)):.3f}")
