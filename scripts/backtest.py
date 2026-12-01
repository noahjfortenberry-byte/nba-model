#!/usr/bin/env python3
"""Walk-forward backtest of the team-strength model on saved results.

For each game, the model is fitted using only games played before that day,
then asked to predict the margin. Compares settings and simple baselines.
Usage: python scripts/backtest.py [path/to/cache.json]
"""
import json
import math
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ratings as rt  # noqa: E402


def load(path):
    cache = json.load(open(path))
    sched = {}
    for key, v in cache.items():
        tid, season = key.split(":")
        sched[(tid, int(season))] = v["games"]
    return sched


def run(games, season, test_from, halflife, k0, prev_weight, hca_fixed=None, min_prior=0):
    """Return list of (predicted margin, actual margin) for games of `season` from test_from on."""
    by_day = {}
    for g in games:
        if g["season"] == season and g["date"][:10] >= test_from:
            by_day.setdefault(g["date"][:10], []).append(g)
    out = []
    for day in sorted(by_day):
        cutoff = day + "T00:00Z"
        train = [g for g in games if g["date"] < cutoff and (g["season"] == season or prev_weight > 0)]
        if len(train) < 100:
            continue
        today = datetime.fromisoformat(day + "T00:00:00+00:00")
        fit = rt.fit_strength(train, season, today, k0=k0, halflife=halflife, prev_weight=prev_weight)
        T = fit["teams"]
        hca = fit["hca"] if hca_fixed is None else hca_fixed
        for g in by_day[day]:
            if g["home"] in T and g["away"] in T:
                pred = T[g["home"]]["net"] - T[g["away"]]["net"] + hca
                out.append((pred, g["hp"] - g["ap"]))
    return out


def score(pairs):
    n = len(pairs)
    mae = sum(abs(p - a) for p, a in pairs) / n
    rmse = math.sqrt(sum((p - a) ** 2 for p, a in pairs) / n)
    win = sum(1 for p, a in pairs if (p > 0) == (a > 0)) / n
    return n, round(mae, 2), round(rmse, 2), round(win, 3)


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "data", "cache.json")
    sched = load(path)
    games = rt.unique_games(sched)
    seasons = sorted({g["season"] for g in games})
    print("games:", len(games), "seasons:", seasons)
    cur, prev = seasons[-1], seasons[-2]
    # Test 1: last full season, no prior season available (like the start of a new year)
    g_prev = [g for g in games if g["season"] == prev]
    start_prev = sorted(g["date"][:10] for g in g_prev)[len(g_prev) // 6]  # skip first ~1/6 of the season
    print("\nTest A: season", prev, "from", start_prev, "(no earlier season used)")
    for hl in (30, 60, 120, 1e6):
        for k0 in (1.5, 3, 6):
            p = run(g_prev, prev, start_prev, hl, k0, 0.0)
            print(f"  halflife={hl:<8} k0={k0:<4}", score(p))
    base = run(g_prev, prev, start_prev, 1e6, 3, 0.0, hca_fixed=2.3)
    print("  fixed home court 2.3:", score(base))
    print("  no-skill baseline (always home +2.3):", score([(2.3, a) for _, a in base]))
    # Test 2: current season using last season as a light prior
    start_cur = sorted(g["date"][:10] for g in games if g["season"] == cur)[40]
    print("\nTest B: season", cur, "from", start_cur, "with last season as prior")
    for pw in (0.0, 0.1, 0.15, 0.3, 0.5):
        p = run(games, cur, start_cur, 60, 3, pw)
        print(f"  prev_weight={pw:<5}", score(p))


if __name__ == "__main__":
    main()
