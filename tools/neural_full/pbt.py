"""Population-based training of the neural player: several PPO learners (rl.py)
run at once on one GPU, each in a league with the others' current weights,
the shipped nets and the scripted pool (PFSP in rl.py re-weights toward who
beats it). Every ``--every`` minutes each member is scored on a standard and a
hard (strong-net) table; within an architecture class the worst member takes
the best's weights and optimizer state and perturbed hyperparameters.

    python tools/neural_full/pbt.py --spec runs/pbt.json [--every 30]

The spec: {"members": {name: {"init": .pt, "widen": 0|4, "cls": "small3",
"workers": 9, "first_seed": N, "hp": {"rl.lr": 1e-4, ...}}}, "common": [--set ...],
"fixed": {"net:<path>": weight}}. Logs to runs/pbt.log."""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = sys.executable
CK = os.path.join(ROOT, "tools", "neural_full", "ckpt")
RES = os.path.join(ROOT, "tools", "league_results")
RUNS = os.path.join(ROOT, "runs")


def log(row):
    row = dict(row, time=time.strftime("%H:%M:%S"))
    with open(os.path.join(RUNS, "pbt.log"), "a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)


def cmd_of(name, m, spec):
    others = ",".join(f"net:tools/neural_full/ckpt/{o}.npz={spec.get('member_weight', 1.0)}"
                      for o in spec["members"] if o != name)
    fixed = ",".join(f"{k}={v}" for k, v in spec.get("fixed", {}).items())
    args = [PY, "tools/neural_full/rl.py", "--init", m["init"], "--out", name, "--updates", "100000",
            "--eval-every", "0", "--first-seed", str(m["first_seed"]),
            "--add-opponents", ",".join(x for x in (others, fixed) if x)]
    if m.get("widen"):
        args += ["--widen", str(m["widen"])]
    sets = list(spec.get("common", [])) + [f"run.workers={m['workers']}"] + [f"{k}={v}" for k, v in m["hp"].items()]
    for s in sets:
        args += ["--set", s]
    return args


def start(name, m, spec):
    out = open(os.path.join(RUNS, f"{name}.out"), "a")
    p = subprocess.Popen(cmd_of(name, m, spec), cwd=ROOT, stdout=out, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    log({"start": name, "pid": p.pid, "hp": m["hp"]})
    return p


def stop(p):
    import signal
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        p.wait(60)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()


def evaluate(path, name, first, games, hard, workers):
    args = [PY, "tools/neural_full/evaluate.py", "--net", path, "--games", str(games), "--workers", str(workers),
            "--set", f"eval.first_seed={first}", "--set", 'run.priority="normal"', "--name", name]
    if hard:
        args.append("--hard")
    args.append("--mix")                    # (beginner, standard, tournament by turns)
    subprocess.run(args, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open(os.path.join(RES, f"neural_full_eval_{name}.json")) as f:
        r = json.load(f)
    os.remove(os.path.join(RES, f"neural_full_eval_{name}.json"))
    by = {k: v["net"]["win"][0] for k, v in r.get("by_difficulty", {}).items() if "|" not in k}
    return r["net"]["win"][0], r["net"]["margin"][0], by


PERTURB = {"rl.lr": (0.7, 1.4), "rl.entropy": (0.6, 1.6), "rl.temperature": (0.9, 1.1), "rl.reward_margin": (0.6, 1.6),
           "rl.clip": (0.8, 1.2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--every", type=float, default=30)
    ap.add_argument("--games", type=int, default=400)
    ap.add_argument("--eval-workers", type=int, default=6)
    ap.add_argument("--gap", type=float, default=0.04)
    a = ap.parse_args()
    with open(a.spec) as f:
        spec = json.load(f)
    rng = random.Random(7)
    procs = {n: start(n, m, spec) for n, m in spec["members"].items()}
    rnd = 0
    try:
        while True:
            time.sleep(a.every * 60)
            rnd += 1
            scores = {}
            for n in spec["members"]:
                src = os.path.join(CK, n + ".npz")
                if not os.path.exists(src):
                    continue
                dst = os.path.join(CK, f"pbt_{n}_r{rnd:02d}.npz")
                shutil.copy(src, dst)
                ws, ms, bd = evaluate(dst, f"pbt_{n}_std", 930000, a.games, False, a.eval_workers)
                wh, mh, _ = evaluate(dst, f"pbt_{n}_hard", 940000, a.games, True, a.eval_workers)
                # (no difficulty may fall below the shipped net's: spec "ref" = its win by difficulty here)
                short = sum(max(0.0, r - bd.get(d, r)) for d, r in spec.get("ref", {}).items())
                scores[n] = {"std": [round(ws, 4), round(ms)], "hard": [round(wh, 4), round(mh)],
                             "by_diff": {d: round(v, 3) for d, v in bd.items()}, "short": round(short, 3),
                             "score": round(ws + wh + (ms + mh) / 40000 - 3 * short, 4), "file": os.path.basename(dst)}
            log({"round": rnd, "scores": scores})
            for n, p in procs.items():              # (a member that died: start it again)
                if p.poll() is not None:
                    procs[n] = start(n, spec["members"][n], spec)
            classes: dict = {}
            for n, s in scores.items():
                classes.setdefault(spec["members"][n]["cls"], []).append((s["score"], n))
            for cls, ms in classes.items():
                if len(ms) < 2:
                    continue
                ms.sort()
                (lo, worst), (hi, best) = ms[0], ms[-1]
                if hi - lo < a.gap:
                    continue
                stop(procs[worst])
                for suf in (".pt", "_opt.pt", ".npz"):
                    if os.path.exists(os.path.join(CK, best + suf)):
                        shutil.copy(os.path.join(CK, best + suf), os.path.join(CK, worst + suf))
                hp = dict(spec["members"][best]["hp"])
                for k, (f0, f1) in PERTURB.items():
                    if k in hp:
                        hp[k] = float(f"{hp[k] * rng.choice((f0, f1)):.3g}")
                spec["members"][worst]["hp"] = hp
                log({"exploit": worst, "from": best, "gap": round(hi - lo, 4), "hp": hp})
                procs[worst] = start(worst, spec["members"][worst], spec)
            with open(a.spec, "w") as f:
                json.dump(spec, f, indent=1)
    finally:
        for p in procs.values():
            stop(p)


if __name__ == "__main__":
    main()
