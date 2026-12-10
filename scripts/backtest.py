#!/usr/bin/env python3
"""Walk-forward backtest of the team-rating model.

Every game is predicted using only games played before it (ratings are refit
once a week), then compared with the real margin. Three predictors are scored:

  1. home court only      - the simplest possible baseline
  2. ratings, no carry-over - team strength from this season only, slow to trust results
  3. ratings (current model) - starts each team at 70% of last season's rating

Data is the saved season schedules the live site collects (history.json and
cache.json on the project's `data` branch). Run:

    python scripts/backtest.py --fetch                  # download the data first
    python scripts/backtest.py --history history.json --cache cache.json

Only ratings are tested here; injuries and market lines have no historical
data, so they can only be evaluated going forward (see the live track record).
"""
import argparse
import json
import math
import os
import sys
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ratings as rt  # noqa: E402

RAW = "https://raw.githubusercontent.com/noahjfortenberry-byte/nba-model/data/"
GAME_SD = 12.5  # points; converts a projected margin into a win probability


def fetch(dest_dir="."):
    for name in ("history.json", "cache.json"):
        path = os.path.join(dest_dir, name)
        with urllib.request.urlopen(RAW + name, timeout=60) as r, open(path, "wb") as f:
            f.write(r.read())
        print(f"downloaded {path}")


def load_games(history_path, cache_path):
    sched = {}
    if history_path and os.path.exists(history_path):
        hist = json.load(open(history_path))
        for season, teams in hist.get("seasons", {}).items():
            for tid, games in teams.items():
                sched[(tid, int(season))] = games
    if cache_path and os.path.exists(cache_path):
        for key, v in json.load(open(cache_path)).items():
            if ":" in key and isinstance(v, dict) and "games" in v:
                tid, season = key.split(":")
                sched[(tid, int(season))] = v["games"]
    games = rt.unique_games(sched)
    games.sort(key=lambda g: g["date"])
    return games


def phi(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def walk_forward(games, seasons, **fit_kwargs):
    """Return rows of (predicted margin, actual margin) for the given seasons."""
    rows = []
    for season in seasons:
        season_games = [g for g in games if g["season"] == season]
        if not season_games:
            continue
        start = datetime.fromisoformat(season_games[0]["date"].replace("Z", "+00:00"))
        weeks = {}
        for g in season_games:
            d = datetime.fromisoformat(g["date"].replace("Z", "+00:00"))
            weeks.setdefault((d - start).days // 7, []).append(g)
        for wk in sorted(weeks):
            batch = weeks[wk]
            cutoff = batch[0]["date"][:10] + "T00:00Z"
            train = [g for g in games if g["date"] < cutoff and g["season"] in (season, season - 1)]
            if not train:
                continue
            today = datetime.fromisoformat(batch[0]["date"][:10] + "T00:00:00+00:00")
            fit = rt.fit_strength(train, season, today, **fit_kwargs)
            hca = max(1.0, min(4.0, fit["hca"]))
            for g in batch:
                th, ta = fit["teams"].get(g["home"]), fit["teams"].get(g["away"])
                if th is None or ta is None:
                    continue
                rows.append((hca + th["net"] - ta["net"], g["hp"] - g["ap"]))
    return rows


def score(rows):
    n = len(rows)
    se = sum((p - a) ** 2 for p, a in rows)
    ae = sum(abs(p - a) for p, a in rows)
    wins = sum(1 for p, a in rows if (p > 0) == (a > 0))
    brier = sum((phi(p / GAME_SD) - (1.0 if a > 0 else 0.0)) ** 2 for p, a in rows) / n
    return {"games": n, "rmse": math.sqrt(se / n), "mae": ae / n, "winner_pct": wins / n, "brier": brier}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--history", default="history.json")
    ap.add_argument("--cache", default="cache.json")
    ap.add_argument("--fetch", action="store_true", help="download history.json and cache.json first")
    ap.add_argument("--seasons", default="2025,2026,2027", help="comma-separated seasons to test")
    args = ap.parse_args()
    if args.fetch:
        fetch(os.path.dirname(os.path.abspath(args.history)) or ".")
    games = load_games(args.history, args.cache)
    if len(games) < 500:
        sys.exit("Not enough saved games found. Run with --fetch, or point --history/--cache at the data files.")
    seasons = [int(s) for s in args.seasons.split(",")]
    print(f"{len(games)} games loaded; testing seasons {seasons}\n")

    home_only = []
    for g in games:
        if g["season"] in seasons:
            home_only.append((2.3, g["hp"] - g["ap"]))
    results = {
        "Home court only": score(home_only),
        "Ratings, no carry-over (k0=3)": score(walk_forward(games, seasons, k0=3.0, halflife=60.0, carry=0.0)),
        "Ratings, current model": score(walk_forward(games, seasons)),
    }
    print(f"{'Model':34s}{'Games':>7s}{'RMSE':>8s}{'MAE':>8s}{'Winner %':>10s}{'Brier':>8s}")
    for name, r in results.items():
        print(f"{name:34s}{r['games']:>7d}{r['rmse']:>8.2f}{r['mae']:>8.2f}{r['winner_pct'] * 100:>9.1f}%{r['brier']:>8.4f}")
    print("\nRMSE/MAE are in points of final margin. Brier uses a normal curve with a "
          f"{GAME_SD}-point spread (0.25 = coin flip, lower is better).")


if __name__ == "__main__":
    main()
