"""Team strength and schedule effects, fitted from game results.

1. fit_strength: opponent-adjusted offense and defense ratings for every team,
   weighted toward recent games, with last season counted lightly.
2. fit_effects: a ridge regression that learns how much back-to-backs, rest,
   dense schedules, travel and altitude actually move the margin, using the
   residuals of the strength model. Estimates are pulled toward sensible
   priors, so a small sample cannot produce wild numbers.
"""
import math
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

# Arena city coordinates (lat, lon), by team code
COORDS = {
    "ATL": (33.757, -84.396), "BOS": (42.366, -71.062), "BKN": (40.683, -73.975),
    "CHA": (35.225, -80.839), "CHI": (41.881, -87.674), "CLE": (41.496, -81.688),
    "DAL": (32.790, -96.810), "DEN": (39.749, -105.008), "DET": (42.341, -83.055),
    "GSW": (37.768, -122.388), "HOU": (29.751, -95.362), "IND": (39.764, -86.156),
    "LAC": (33.944, -118.341), "LAL": (34.043, -118.267), "MEM": (35.138, -90.051),
    "MIA": (25.781, -80.187), "MIL": (43.045, -87.917), "MIN": (44.979, -93.276),
    "NOP": (29.949, -90.082), "NYK": (40.751, -73.994), "OKC": (35.463, -97.515),
    "ORL": (28.539, -81.384), "PHI": (39.901, -75.172), "PHX": (33.446, -112.071),
    "POR": (45.532, -122.667), "SAC": (38.580, -121.500), "SAS": (29.427, -98.438),
    "TOR": (43.643, -79.379), "UTA": (40.768, -111.901), "WAS": (38.898, -77.021),
}
ALTITUDE = {"DEN": 1.0, "UTA": 0.7}

FEATURES = ["back_to_back", "rested", "three_in_four", "four_in_six", "travel_1000mi", "altitude"]
# Prior effect on the home margin, in points (before the data speaks)
PRIORS = [-1.8, 0.3, -0.6, -0.4, -0.4, 0.8]
RIDGE_LAMBDA = 2000.0

_et_cache = {}


def to_dt(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def et_date(iso):
    d = _et_cache.get(iso)
    if d is None:
        d = to_dt(iso).astimezone(ET).date()
        _et_cache[iso] = d
    return d


def haversine(a, b):
    r = 3958.8
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


# --------------------------------------------------------------------------
def unique_games(schedules):
    """schedules: {(team_id, season): [entries]} -> list of games, home view."""
    out = {}
    for (tid, season), lst in schedules.items():
        for g in lst:
            if g["home"]:
                out[(g["date"], str(tid), str(g["opp"]))] = {
                    "date": g["date"], "home": str(tid), "away": str(g["opp"]),
                    "hp": g["pts"], "ap": g["opp_pts"], "season": season}
    return list(out.values())


def _solve_od(games, weights, mu, k0, prior_o, prior_d, iters):
    """Offense/defense ratings shrunk toward a prior (zero, or last season's rating)."""
    teams = sorted({g["home"] for g in games} | {g["away"] for g in games})
    O = {t: 0.0 for t in teams}
    D = {t: 0.0 for t in teams}
    tot = sum(weights)
    H = 2.5
    for _ in range(iters):
        no = {t: 0.0 for t in teams}
        nd = {t: 0.0 for t in teams}
        den = {t: 0.0 for t in teams}
        for g, wi in zip(games, weights):
            h, a = g["home"], g["away"]
            no[h] += wi * (g["hp"] - mu - D[a] - H / 2)
            no[a] += wi * (g["ap"] - mu - D[h] + H / 2)
            nd[h] += wi * (g["ap"] - mu - O[a] + H / 2)
            nd[a] += wi * (g["hp"] - mu - O[h] - H / 2)
            den[h] += wi
            den[a] += wi
        for t in teams:
            O[t] = 0.5 * O[t] + 0.5 * (no[t] + k0 * prior_o.get(t, 0.0)) / (den[t] + k0)
            D[t] = 0.5 * D[t] + 0.5 * (nd[t] + k0 * prior_d.get(t, 0.0)) / (den[t] + k0)
        if tot > 0:
            num = sum(wi * (g["hp"] - g["ap"] - ((O[g["home"]] - D[g["home"]]) - (O[g["away"]] - D[g["away"]])))
                      for g, wi in zip(games, weights))
            H = num / tot
    return O, D, H


def fit_strength(games, current_season, today, k0=8.0, halflife=60.0, carry=0.7, iters=80):
    """Opponent-adjusted offense (off) and defense (def, points allowed above
    average; lower is better). net = off - def is the margin vs an average team.

    Each team starts the season at `carry` times its rating from last season
    and moves toward this season's results, with recent games weighted more.
    Settings were chosen by replaying four seasons of games (see scripts/tune.py)."""
    if not games:
        return {"teams": {}, "mu": 110.0, "hca": 2.3, "n": 0}
    teams = sorted({g["home"] for g in games} | {g["away"] for g in games})
    cur = [g for g in games if g["season"] >= current_season]
    prev = [g for g in games if g["season"] == current_season - 1]
    prior_o, prior_d = {}, {}
    if prev and carry:
        po, pd_, _ = _solve_od(prev, [1.0] * len(prev), sum(g["hp"] + g["ap"] for g in prev) / (2 * len(prev)),
                               k0, {}, {}, iters)
        prior_o = {t: carry * v for t, v in po.items()}
        prior_d = {t: carry * v for t, v in pd_.items()}
    pool = cur if cur or not prev else prev
    if not cur:
        # Season has not started: ratings are just the carried-over prior
        mu = sum(g["hp"] + g["ap"] for g in pool) / (2 * len(pool))
        return {"teams": {t: {"off": prior_o.get(t, 0.0), "def": prior_d.get(t, 0.0),
                              "net": prior_o.get(t, 0.0) - prior_d.get(t, 0.0)} for t in teams},
                "mu": mu, "hca": 2.3, "n": len(games)}
    w = [max(0.5 ** (max(0, (today - to_dt(g["date"])).days) / halflife), 1e-3) for g in cur]
    mu = sum(wi * (g["hp"] + g["ap"]) for g, wi in zip(cur, w)) / (2 * sum(w))
    O, D, H = _solve_od(cur, w, mu, k0, prior_o, prior_d, iters)
    for t in teams:
        O.setdefault(t, prior_o.get(t, 0.0))
        D.setdefault(t, prior_d.get(t, 0.0))
    return {"teams": {t: {"off": O[t], "def": D[t], "net": O[t] - D[t]} for t in teams},
            "mu": mu, "hca": H, "n": len(games)}


# --------------------------------------------------------------------------
def venue(entry, tid):
    return str(tid) if entry["home"] else str(entry["opp"])


def team_features(lst, idx, tid, loc):
    """Situation of team `tid` for entry idx of its chronological list.
    loc maps team_id -> (lat, lon) of that team's arena."""
    e = lst[idx]
    d = et_date(e["date"])
    prev = lst[idx - 1] if idx > 0 else None
    gap = (d - et_date(prev["date"])).days if prev else None
    c4 = c6 = 1
    j = idx - 1
    while j >= 0:
        dd = (d - et_date(lst[j]["date"])).days
        if dd > 5:
            break
        c6 += 1
        if dd <= 3:
            c4 += 1
        j -= 1
    miles = 0.0
    if prev:
        a, b = loc.get(venue(prev, tid)), loc.get(venue(e, tid))
        if a and b:
            miles = haversine(a, b)
    return {"gap": gap, "back_to_back": 1.0 if gap == 1 else 0.0,
            "rested": 1.0 if (gap is None or gap >= 3) else 0.0,
            "three_in_four": 1.0 if c4 >= 3 else 0.0, "four_in_six": 1.0 if c6 >= 4 else 0.0,
            "miles": miles, "games_in_4": c4, "games_in_6": c6}


def game_vector(fh, fa, alt):
    return [fh["back_to_back"] - fa["back_to_back"], fh["rested"] - fa["rested"],
            fh["three_in_four"] - fa["three_in_four"], fh["four_in_six"] - fa["four_in_six"],
            (fh["miles"] - fa["miles"]) / 1000.0, alt]


def solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        piv = M[c][c]
        if abs(piv) < 1e-12:
            continue
        for r in range(n):
            if r != c:
                f = M[r][c] / piv
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    return [M[i][n] / M[i][i] if abs(M[i][i]) > 1e-12 else 0.0 for i in range(n)]


def ridge(X, y, prior, lam):
    k = len(prior)
    A = [[lam if i == j else 0.0 for j in range(k)] for i in range(k)]
    b = [lam * p for p in prior]
    for xi, yi in zip(X, y):
        for i in range(k):
            b[i] += xi[i] * yi
            for j in range(k):
                A[i][j] += xi[i] * xi[j]
    return solve(A, b)


def build_team_lists(schedules):
    """Merge each team's seasons into one chronological list."""
    lists = {}
    for (tid, _season), lst in schedules.items():
        lists.setdefault(str(tid), []).extend(lst)
    for tid in lists:
        lists[tid].sort(key=lambda g: g["date"])
    return lists


def fit_effects(games, ratings, team_lists, loc, code_of):
    """Learn the schedule effects from rating residuals. Returns
    (coefficients list, residual standard deviation, rows used)."""
    pos = {tid: {(e["date"], str(e["opp"])): i for i, e in enumerate(lst)} for tid, lst in team_lists.items()}
    R = {t: v["net"] for t, v in ratings["teams"].items()}
    X, y = [], []
    for g in games:
        h, a = g["home"], g["away"]
        if h not in R or a not in R:
            continue
        ih, ia = pos.get(h, {}).get((g["date"], a)), pos.get(a, {}).get((g["date"], h))
        if ih is None or ia is None:
            continue
        fh = team_features(team_lists[h], ih, h, loc)
        fa = team_features(team_lists[a], ia, a, loc)
        X.append(game_vector(fh, fa, ALTITUDE.get(code_of.get(h), 0.0)))
        y.append((g["hp"] - g["ap"]) - ratings["hca"] - (R[h] - R[a]))
    beta = ridge(X, y, PRIORS, RIDGE_LAMBDA)
    if X:
        resid = [yi - sum(b * xi for b, xi in zip(beta, row)) for row, yi in zip(X, y)]
        sd_resid = math.sqrt(sum(r * r for r in resid) / len(resid))
    else:
        sd_resid = 12.0
    return beta, sd_resid, len(X)


def describe_spots(f, is_home, host_code):
    """Plain-language notes about a team's schedule situation."""
    out = []
    if f["back_to_back"]:
        out.append("Back-to-back: second game in two nights")
    elif f["gap"] is not None and f["gap"] >= 3:
        out.append(f"{f['gap'] - 1} days off before this game")
    if f["games_in_4"] >= 3 and not f["back_to_back"]:
        out.append(f"Game {f['games_in_4']} in 4 nights")
    elif f["games_in_4"] >= 3:
        out.append(f"Game {f['games_in_4']} in 4 nights")
    if f["games_in_6"] >= 4 and f["games_in_4"] < 3:
        out.append(f"Game {f['games_in_6']} in 6 nights")
    if f["miles"] >= 600:
        out.append(f"Traveled about {int(round(f['miles'], -1)):,} miles since the last game")
    if not is_home and host_code in ALTITUDE:
        out.append("Playing at altitude")
    return out
