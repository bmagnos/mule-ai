"""Does a computer build big blocks of its own land? The same games (seed,
table, seat) played with each subject in the seat:

* largest block: the biggest group of its plots joined side by side, at game end;
* mean block size; % of its plots in a block of 3 or more;
* bonus%: working plots with an own side neighbour on the same good;
* $/plot/round: what its plots made per round (units x store price) / its plots.

    python tools/neural_full/block_metrics.py --net tools/neural_full/ckpt/small2.npz --games 50 --workers 3
Maps of a few final boards: screenshots/neural_full/blocks_<seed>_<subject>.png
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from tools.neural_full import common as C                                   # noqa: E402

import numpy as np                                                          # noqa: E402

TABLES = (("original", "original", "original"), ("p:adaptive", "cunning", "p:contender"),
          ("cunning", "cunning:ruthless", "p:powerlord"), ("p:adaptive", "p:champion", "original"))
_NET: dict = {}


def components(colony, p):
    mine = {pl.index for pl in colony.players[p].plots if not pl.is_town}
    seen, sizes = set(), []
    for i in mine:
        if i in seen:
            continue
        stack, n = [i], 0
        seen.add(i)
        while stack:
            x = stack.pop()
            n += 1
            for nb in colony.neighbours(colony.all_plots()[x]):
                if nb.index in mine and nb.index not in seen:
                    seen.add(nb.index)
                    stack.append(nb.index)
        sizes.append(n)
    return sizes


def board_stats(colony, p):
    plots = [pl for pl in colony.players[p].plots if not pl.is_town]
    prod = [pl for pl in plots if pl.outfit is not None]
    bonus = sum(1 for pl in prod if any(nb.outfit is pl.outfit and nb.owner is not None and nb.owner.number == p
                                        for nb in colony.neighbours(pl)))
    sizes = components(colony, p)
    counts = [sum(1 for pl in prod if int(pl.outfit) == g) for g in range(4)]
    cry = [pl.crystite for pl in prod if int(pl.outfit) == 3]
    free_cry = [pl.crystite for pl in colony.all_plots() if not pl.is_town]
    return {"mules": sum(counts), "tripled": sum(3 * (c // 3) for c in counts),
            "stranded": sum(c for c in counts if c in (1, 2)), "goods": sum(1 for c in counts if c),
            "cry_mules": len(cry), "cry_level": sum(cry), "map_cry": float(np.mean(free_cry)),
            "plots": len(plots), "prod": len(prod), "bonus": bonus, "largest": max(sizes, default=0),
            "mean_block": float(np.mean(sizes)) if sizes else 0.0, "in3": sum(s for s in sizes if s >= 3)}


def subject(who, seed):
    if who.endswith(".npz"):
        from mods.ai_personalities.strategies import neural_full as NF
        net = _NET.get(who) or _NET.setdefault(who, NF.NumpyNet(who))
        me = NF.NeuralFullStrategy(net, seed=seed, teacher_id="adaptive")
        if os.environ.get("GRANT_TEACHER"):
            from tools.neural_full import teachers as TT
            b, f = (float(x) for x in os.environ["GRANT_TEACHER"].split(","))
            me.land_grant_plot = lambda colony, player, from_plot: TT.block_pick(colony, player, from_plot, b, f)
        return me
    return who


def one(task):
    seed, table, seat, who = task
    from mule_game.sim.game import play_game
    from mule_game.world.auction import store_price
    ents = list(table)
    ents.insert(seat, subject(who, seed * 4 + seat))
    money, st, board = [], {}, None

    def obs(stage, colony, info=None):
        nonlocal board
        if stage != "production":
            return
        plots = [pl for pl in colony.players[seat].plots if not pl.is_town]
        if plots:
            money.append(sum(pl.production * store_price(colony, int(pl.outfit)) for pl in plots
                             if pl.outfit is not None) / len(plots))
        if colony.round == colony.last_round:
            st.update(board_stats(colony, seat))
            board = [(pl.index, pl.owner.number if pl.owner is not None else -1,
                      int(pl.outfit) if pl.outfit is not None else -1, pl.is_town, pl.terrain.name)
                     for pl in colony.all_plots()]
    r = play_game(seed, "tournament", ents, engine="c", observer=obs)
    st["per_plot_round"] = float(np.mean(money)) if money else 0.0
    rec = r.record
    for g, t in rec["trades"].items():
        st[f"sold_{g}"], st[f"earned_{g}"] = t["sold"][seat], t["earned"][seat]
        st[f"bought_{g}"], st[f"spent_{g}"] = t["bought"][seat], t["spent"][seat]
        allsold, allearn = sum(t["sold"]), sum(t["earned"])
        st[f"mkt_{g}"] = allearn / allsold if allsold else 0.0
    lb = rec["land_bought"][seat]
    st["land_bought"], st["land_late"] = len(lb), sum(1 for x in lb if x[0] >= 8)
    st["land_spent"] = sum(x[1] for x in lb)
    mb = rec["mules_by_round"]
    st["mules_r8"] = sum(mb[min(7, len(mb) - 1)][seat]) if mb else 0
    st["mules_end"] = sum(mb[-1][seat]) if mb else 0
    st["pub"] = rec["pub"][seat]
    st["held_end"] = sum(rec["held"][seat])
    st["pirates"] = sum(1 for e in rec["events"] if e[1] == "pirate_ship")
    return {"seed": seed, "seat": seat, "table": table, "who": who, "out": C.outcome(r, seat), "stats": st,
            "board": board}


def draw(board, seat, path, title):
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame
    pygame.init()
    cell, cols = 64, 9
    surf = pygame.Surface((cols * cell, 5 * cell + 28))
    surf.fill((20, 20, 20))
    font = pygame.font.SysFont("arial", 16, bold=True)
    owners = [(230, 70, 70), (70, 140, 240), (240, 200, 60), (90, 200, 90)]
    for idx, own, good, town, terr in board:
        r, c = divmod(idx, cols)
        rect = pygame.Rect(c * cell + 1, r * cell + 29, cell - 2, cell - 2)
        base = (60, 60, 60) if town else (95, 80, 55) if "MOUNT" in terr else (50, 90, 120) if terr == "RIVER" else (110, 100, 70)
        col = owners[own % 4] if own >= 0 else base
        if own >= 0 and own != seat:
            col = tuple(int(x * 0.45) for x in col)
        pygame.draw.rect(surf, col, rect)
        if own == seat:
            pygame.draw.rect(surf, (255, 255, 255), rect, 3)
        if good >= 0:
            surf.blit(font.render("FESC"[good], True, (0, 0, 0)), (rect.x + 24, rect.y + 20))
    surf.blit(font.render(title, True, (255, 255, 255)), (6, 5))
    pygame.image.save(surf, path)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--net", required=True)
    ap.add_argument("--games", type=int, default=50)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--first-seed", type=int, default=810000)
    ap.add_argument("--shots", type=int, default=4)
    ap.add_argument("--name", default=None)
    ap.add_argument("--net-only", action="store_true")
    a = ap.parse_args(argv)
    ap2 = a
    subjects = [a.net] if a.net_only else [a.net, "p:adaptive", "cunning", "original"]
    tasks = [(a.first_seed + i, TABLES[i % 4], (i // 4) % 4, w) for i in range(a.games) for w in subjects]
    with mp.Pool(a.workers, initializer=C.worker_init, initargs=("below",)) as pool:
        rows = pool.map(one, tasks, chunksize=1)
    name = a.name or os.path.splitext(os.path.basename(a.net))[0]
    summary = {}
    for w in subjects:
        R = [r for r in rows if r["who"] == w]
        S = [r["stats"] for r in R]
        n = len(R)
        key = "net" if w == a.net else w
        summary[key] = {
            "largest_block": round(float(np.mean([s["largest"] for s in S])), 2),
            "mean_block": round(float(np.mean([s["mean_block"] for s in S])), 2),
            "in_block3%": round(sum(s["in3"] for s in S) / max(1, sum(s["plots"] for s in S)), 3),
            "bonus%": round(sum(s["bonus"] for s in S) / max(1, sum(s["prod"] for s in S)), 3),
            "plots": round(float(np.mean([s["plots"] for s in S])), 2),
            "tripled%": round(sum(s["tripled"] for s in S) / max(1, sum(s["mules"] for s in S)), 3),
            "stranded%": round(sum(s["stranded"] for s in S) / max(1, sum(s["mules"] for s in S)), 3),
            "goods_used": round(float(np.mean([s["goods"] for s in S])), 2),
            "crystite_mules": round(float(np.mean([s["cry_mules"] for s in S])), 2),
            "crystite_level/mule": round(sum(s["cry_level"] for s in S) / max(1, sum(s["cry_mules"] for s in S)), 2),
            **{f"sell_{g}": round(sum(s.get(f"earned_{g}", 0) for s in S) / max(1, sum(s.get(f"sold_{g}", 0) for s in S)), 1)
               for g in ("food", "energy", "smithore", "crystite")},
            **{f"units_sold_{g}": round(float(np.mean([s.get(f"sold_{g}", 0) for s in S])), 1)
               for g in ("food", "energy", "smithore", "crystite")},
            **{f"buy_{g}": round(sum(s.get(f"spent_{g}", 0) for s in S) / max(1, sum(s.get(f"bought_{g}", 0) for s in S)), 1)
               for g in ("food", "energy", "smithore", "crystite")},
            "market_net$": round(float(np.mean([sum(s.get(f"earned_{g}", 0) - s.get(f"spent_{g}", 0)
                                                    for g in ("food", "energy", "smithore", "crystite")) for s in S]))),
            "land_bought": round(float(np.mean([s["land_bought"] for s in S])), 2),
            "land_bought_r8+": round(float(np.mean([s["land_late"] for s in S])), 2),
            "land_price": round(sum(s["land_spent"] for s in S) / max(1, sum(s["land_bought"] for s in S))),
            "mules_r8": round(float(np.mean([s["mules_r8"] for s in S])), 2),
            "mules_end": round(float(np.mean([s["mules_end"] for s in S])), 2),
            "pub$": round(float(np.mean([s["pub"] for s in S]))),
            "held_end": round(float(np.mean([s["held_end"] for s in S])), 1),
            "$/plot/round": round(float(np.mean([r["stats"]["per_plot_round"] for r in R])), 1),
            "win": round(float(np.mean([r["out"]["win"] for r in R])), 3),
            "margin": round(float(np.mean([r["out"]["margin"] for r in R]))), "n": n}
    print(json.dumps(summary, indent=1))
    with open(os.path.join(C.RESULTS, f"neural_full_blocks_{name}.json"), "w") as f:
        json.dump({"summary": summary, "rows": rows}, f)
    shots = os.path.join(ROOT, "screenshots", "neural_full")
    os.makedirs(shots, exist_ok=True)
    for i in range(min(a.shots, a.games)):
        for w in subjects:
            r = next(r for r in rows if r["seed"] == a.first_seed + i and r["who"] == w)
            lab = "net" if w == a.net else w.replace(":", "_")
            s = r["stats"]
            draw(r["board"], r["seat"], os.path.join(shots, f"blocks_{r['seed']}_{lab}.png"),
                 f"{lab} seat {r['seat'] + 1}: largest block {s['largest']}, {s['plots']} plots, margin {r['out']['margin']:+d}")


if __name__ == "__main__":
    main()
