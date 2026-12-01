#!/usr/bin/env python3
"""Fetch NBA data, run the model, and write docs/data.json.

Sources (all free, no key needed):
  - ESPN:      schedule, DraftKings lines, standings, team schedules, injuries
  - Kalshi:    prediction-market "wins by over N points" contracts
  - Polymarket: prediction-market moneyline and spread contracts
Optional:
  - The Odds API (set the ODDS_API_KEY secret) adds more sportsbooks.

Only the Python standard library is used.
"""
import json
import math
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_V2 = "https://site.api.espn.com/apis/v2/sports/basketball/nba"
POLY = "https://gamma-api.polymarket.com"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
ODDS = "https://api.the-odds-api.com/v4"

ET = ZoneInfo("America/New_York")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAYS_AHEAD = 3  # today plus the next two days

# Model constants (points)
HOME_COURT = 2.3
BACK_TO_BACK = -2.0
EXTRA_REST = 0.5  # 3+ days off
GAME_SD = 12.0  # standard deviation of an NBA game margin
STATUS_WEIGHT = {"Out": 1.0, "Doubtful": 0.75, "Questionable": 0.35,
                 "Day-to-day": 0.3, "Probable": 0.1}
SEVERITY = ["Out", "Doubtful", "Questionable", "Day-to-day", "Probable"]

ALIASES = {"NY": "NYK", "GS": "GSW", "UTAH": "UTA", "SA": "SAS", "NO": "NOP",
           "WSH": "WAS", "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


def log(msg):
    print(msg, flush=True)


def code(abbr):
    a = (abbr or "").upper()
    return ALIASES.get(a, a)


def http_json(url, tries=3, timeout=25):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (compatible; nba-model-site/1.0)",
                "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r), r.headers
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    log(f"WARN fetch failed: {url} ({last})")
    return None, None


def j(url):
    return http_json(url)[0]


def num(x, default=None):
    try:
        if isinstance(x, dict):
            x = x.get("value", x.get("displayValue"))
        return float(x)
    except (TypeError, ValueError):
        return default


def win_pct(rec):
    m = re.match(r"^(\d+)-(\d+)", rec or "")
    if not m:
        return None
    w, l = int(m[1]), int(m[2])
    return w / (w + l) if w + l else None


def american_to_prob(s):
    try:
        v = float(str(s).replace("+", ""))
    except ValueError:
        return None
    return 100 / (v + 100) if v > 0 else -v / (-v + 100)


def to_dt(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


# --------------------------------------------------------------------------
# ESPN
# --------------------------------------------------------------------------
def load_scoreboard():
    now = datetime.now(ET)
    events, seen = [], set()
    season = None
    for d in range(DAYS_AHEAD):
        day = (now + timedelta(days=d)).strftime("%Y%m%d")
        data = j(f"{ESPN}/scoreboard?dates={day}")
        if not data:
            continue
        season = season or data.get("leagues", [{}])[0].get("season", {}).get("year")
        for ev in data.get("events", []):
            if ev["id"] in seen:
                continue
            seen.add(ev["id"])
            events.append(ev)
    if not events and season is None:
        raise RuntimeError("ESPN scoreboard returned nothing")
    return events, season or now.year


def parse_event(ev):
    c = ev["competitions"][0]
    teams = {}
    for comp in c["competitors"]:
        t = comp["team"]
        recs = {r.get("type"): r.get("summary") for r in comp.get("records", [])}
        leaders = {}
        for l in comp.get("leaders") or []:
            if l.get("leaders"):
                a = l["leaders"][0]
                leaders[l["name"]] = {"id": str(a["athlete"]["id"]),
                                      "name": a["athlete"]["displayName"],
                                      "val": num(a.get("displayValue"))}
        teams[comp["homeAway"]] = {
            "id": str(t["id"]), "abbr": t["abbreviation"], "code": code(t["abbreviation"]),
            "name": t["name"], "full": t["displayName"],
            "record": recs.get("total"), "home_rec": recs.get("home"),
            "road_rec": recs.get("road"), "leaders": leaders}
    return {"id": ev["id"], "start": ev["date"], "state": ev["status"]["type"]["state"],
            "completed": ev["status"]["type"].get("completed", False),
            "odds": (c.get("odds") or [None])[0], "home": teams["home"], "away": teams["away"]}


def espn_book(odds, home_abbr):
    """Return (provider, home_spread, total, home_prob) from ESPN's odds block."""
    if not odds:
        return None
    provider = (odds.get("provider") or {}).get("displayName") or "DraftKings"
    spread = None
    line = ((odds.get("pointSpread") or {}).get("home") or {}).get("close", {}).get("line")
    if line not in (None, ""):
        spread = num(line)
    elif odds.get("spread") is not None:
        fav_home = (odds.get("homeTeamOdds") or {}).get("favorite")
        spread = -abs(odds["spread"]) if fav_home else abs(odds["spread"])
    ml = odds.get("moneyline") or {}
    ph = american_to_prob(((ml.get("home") or {}).get("close") or {}).get("odds"))
    pa = american_to_prob(((ml.get("away") or {}).get("close") or {}).get("odds"))
    prob = ph / (ph + pa) if ph and pa else None
    return provider, spread, num(odds.get("overUnder")), prob


def load_standings():
    data = j(f"{ESPN_V2}/standings")
    out = {}
    for ch in (data or {}).get("children", []):
        for e in ch.get("standings", {}).get("entries", []):
            s = {x["name"]: x for x in e.get("stats", [])}
            w, l = num(s.get("wins"), 0), num(s.get("losses"), 0)
            out[str(e["team"]["id"])] = {
                "gp": w + l, "wins": w, "losses": l,
                "diff": num(s.get("differential"), 0.0),
                "pf": num(s.get("avgPointsFor")), "pa": num(s.get("avgPointsAgainst")),
                "home": (s.get("Home") or {}).get("displayValue"),
                "road": (s.get("Road") or {}).get("displayValue"),
                "l10": (s.get("Last Ten Games") or {}).get("displayValue")}
    return out


_sched_cache = {}


def load_schedule(tid, season):
    key = (tid, season)
    if key in _sched_cache:
        return _sched_cache[key]
    data = j(f"{ESPN}/teams/{tid}/schedule?season={season}")
    games = []
    for ev in (data or {}).get("events", []):
        c = ev["competitions"][0]
        if not c["status"]["type"].get("completed"):
            continue
        me = next((x for x in c["competitors"] if str(x["team"]["id"]) == str(tid)), None)
        opp = next((x for x in c["competitors"] if str(x["team"]["id"]) != str(tid)), None)
        if not me or not opp:
            continue
        pts, opts = num(me.get("score")), num(opp.get("score"))
        if pts is None or opts is None:
            continue
        games.append({"date": ev["date"], "opp": str(opp["team"]["id"]),
                      "home": me["homeAway"] == "home", "pts": pts, "opp_pts": opts})
    games.sort(key=lambda g: g["date"])
    _sched_cache[key] = games
    return games


def load_injuries():
    data = j(f"{ESPN}/injuries")
    out = {}
    for team in (data or {}).get("injuries", []):
        items = []
        for i in team.get("injuries", []):
            ath = i.get("athlete") or {}
            aid = None
            for l in ath.get("links", []):
                m = re.search(r"/id/(\d+)", l.get("href", ""))
                if m:
                    aid = m[1]
                    break
            status = (i.get("status") or "").lower()
            text = (i.get("shortComment") or "").lower()
            if "out" in status or "out for" in status:
                level = "Out"
            elif "doubtful" in text:
                level = "Doubtful"
            elif "questionable" in text:
                level = "Questionable"
            elif "probable" in text:
                level = "Probable"
            elif "day" in status:
                level = "Day-to-day"
            else:
                level = (i.get("status") or "Unknown").title()
            items.append({"name": ath.get("displayName", "Unknown"), "id": aid, "level": level,
                          "detail": ((i.get("details") or {}).get("type") or "").lower()})
        out[str(team.get("id"))] = items
    return out


# --------------------------------------------------------------------------
# Prediction markets and extra books
# --------------------------------------------------------------------------
def implied_spread(points):
    """points: [(x, p)] where p = P(home margin > x). Returns the home spread
    (negative means home favored) where p crosses 50%, or None."""
    pts = sorted(points)
    if len(pts) < 2:
        return None
    mono, cur = [], 1.0
    for x, p in pts:
        cur = min(cur, p)
        mono.append((x, cur))
    for (x0, p0), (x1, p1) in zip(mono, mono[1:]):
        if p0 >= 0.5 >= p1:
            x = (x0 + x1) / 2 if p0 == p1 else x0 + (p0 - 0.5) / (p0 - p1) * (x1 - x0)
            return round(-x, 1)
    return None


def cover_point(team_is_home, line, p):
    """A team covers 'line' if its margin > -line. Convert to (x, P(home margin > x))."""
    return (-line, p) if team_is_home else (line, 1 - p)


def load_polymarket():
    events = []
    for off in range(0, 800, 100):
        d = j(f"{POLY}/events?tag_slug=nba&active=true&closed=false&limit=100&offset={off}")
        if not d:
            break
        events += d
        if len(d) < 100:
            break
    out = {}
    for e in events:
        m = re.match(r"^nba-([a-z]+)-([a-z]+)-(\d{4}-\d{2}-\d{2})$", e.get("slug", ""))
        if m:
            out.setdefault((code(m[1]), code(m[2])), []).append((m[3], e))
    return out


def poly_for_game(g, poly):
    cands = poly.get((g["away"]["code"], g["home"]["code"]), [])
    gdate = to_dt(g["start"]).astimezone(ET).date()
    best = None
    for d, e in cands:
        diff = abs((datetime.strptime(d, "%Y-%m-%d").date() - gdate).days)
        if diff <= 1 and (best is None or diff < best[0]):
            best = (diff, e)
    if not best:
        return None
    e = best[1]
    home_nick, away_nick = g["home"]["name"].lower(), g["away"]["name"].lower()
    points, vols, prob = [], [], None
    for m in e.get("markets", []):
        kind = m.get("sportsMarketType")
        try:
            prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
            outcomes = json.loads(m.get("outcomes") or "[]")
        except (ValueError, TypeError):
            continue
        if len(prices) < 2:
            continue
        if kind == "moneyline":
            for name, p in zip(outcomes, prices):
                if name.lower() == home_nick:
                    prob = p
        elif kind == "spreads":
            mm = re.match(r"Spread: (.+?) \(([+-]?\d+(?:\.\d+)?)\)", m.get("question", ""))
            if not mm:
                continue
            team, line = mm[1].lower(), float(mm[2])
            if team == home_nick:
                is_home = True
            elif team == away_nick:
                is_home = False
            else:
                continue
            points.append((cover_point(is_home, line, prices[0]), float(m.get("volume") or 0)))
    liquid = [p for p, v in points if v >= 500]
    use = liquid if len(liquid) >= 3 else [p for p, _ in points]
    spread = implied_spread(use)
    if spread is None and prob is None:
        return None
    return {"spread": spread, "home_prob": prob,
            "url": f"https://polymarket.com/event/{e.get('slug')}"}


def load_kalshi():
    markets, cursor = [], None
    for _ in range(10):
        url = f"{KALSHI}/markets?series_ticker=KXNBASPREAD&status=open&limit=1000"
        if cursor:
            url += f"&cursor={cursor}"
        d = j(url)
        if not d:
            break
        markets += d.get("markets", [])
        cursor = d.get("cursor")
        if not cursor:
            break
    out = {}
    for m in markets:
        mm = re.match(r"^KXNBASPREAD-(\d{2})([A-Z]{3})(\d{2})([A-Z]{6})-([A-Z]+)(\d+)$",
                      m.get("ticker", ""))
        if not mm or mm[2] not in MONTHS:
            continue
        date = datetime(2000 + int(mm[1]), MONTHS[mm[2]], int(mm[3])).date()
        teams = mm[4]
        away, home = code(teams[:3]), code(teams[3:])
        try:
            bid = float(m.get("yes_bid_dollars") or 0)
            ask = float(m.get("yes_ask_dollars") or 0)
            last = float(m.get("last_price_dollars") or 0)
        except ValueError:
            continue
        if bid > 0 and ask > 0 and ask - bid <= 0.15:
            p = (bid + ask) / 2
        elif last > 0:
            p = last
        else:
            continue
        strike = m.get("floor_strike")
        if strike is None:
            continue
        out.setdefault((away, home), {}).setdefault(date, []).append(
            (code(mm[5]), float(strike), p))
    return out


def kalshi_for_game(g, kal):
    by_date = kal.get((g["away"]["code"], g["home"]["code"]))
    if not by_date:
        return None
    gdate = to_dt(g["start"]).astimezone(ET).date()
    best = min(by_date, key=lambda d: abs((d - gdate).days))
    if abs((best - gdate).days) > 1:
        return None
    pts = []
    for team, strike, p in by_date[best]:
        is_home = team == g["home"]["code"]
        if not is_home and team != g["away"]["code"]:
            continue
        # P(team wins by over strike) = p  ->  covers a line of -strike
        pts.append(cover_point(is_home, -strike, p))
    return implied_spread(pts)


def load_odds_api():
    key = os.environ.get("ODDS_API_KEY")
    if not key:
        return {}, None
    url = (f"{ODDS}/sports/basketball_nba/odds?regions=us&markets=spreads"
           f"&oddsFormat=american&apiKey={key}")
    data, headers = http_json(url)
    remaining = headers.get("x-requests-remaining") if headers else None
    out = {}
    for ev in data or []:
        books = {}
        for b in ev.get("bookmakers", []):
            for mk in b.get("markets", []):
                if mk.get("key") != "spreads":
                    continue
                for o in mk.get("outcomes", []):
                    if o.get("name") == ev.get("home_team") and o.get("point") is not None:
                        books[b["title"]] = float(o["point"])
        out[(ev.get("home_team"), ev.get("away_team"))] = books
    return out, remaining


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------
def rest_info(sched, start_iso):
    start_et = to_dt(start_iso).astimezone(ET).date()
    prior = [g for g in sched if to_dt(g["date"]).astimezone(ET).date() < start_et]
    if not prior:
        return None
    return (start_et - to_dt(prior[-1]["date"]).astimezone(ET).date()).days


def rest_effect(days):
    if days is None:
        return 0.0
    if days <= 1:
        return BACK_TO_BACK
    if days >= 3:
        return EXTRA_REST
    return 0.0


def team_rating(standing, sched):
    if not standing:
        return None, None
    gp = standing["gp"]
    base = standing["diff"] * gp / (gp + 10)
    last = sched[-10:]
    l10 = sum(g["pts"] - g["opp_pts"] for g in last) / len(last) if last else None
    rating = 0.75 * base + 0.25 * (l10 * 0.5) if l10 is not None else base
    return rating, l10


def injury_penalty(items, leaders):
    scorer = leaders.get("pointsPerGame") or {}
    others = {(leaders.get(k) or {}).get("id") for k in ("reboundsPerGame", "assistsPerGame")}
    total, shown = 0.0, []
    for it in items:
        mult = STATUS_WEIGHT.get(it["level"])
        if mult is None:
            continue
        if (it["id"] and it["id"] == scorer.get("id")) or it["name"] == scorer.get("name"):
            weight = max(1.0, 0.14 * (scorer.get("val") or 0))
        elif it["id"] in others:
            weight = 1.0
        else:
            weight = 0.5
        total += weight * mult
        shown.append(it)
    shown.sort(key=lambda i: SEVERITY.index(i["level"]) if i["level"] in SEVERITY else 9)
    return min(total, 9.0), shown


def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def fmt_inj(it):
    d = f" ({it['detail']})" if it["detail"] else ""
    return f"{it['name']}: {it['level'].lower()}{d}"


def fnum(x, signed=True):
    return f"{x:+.1f}" if signed else f"{x:.1f}"


def build_edges(side, other, info, opp_info):
    adv, dis = [], []
    name = side["name"]
    if info["is_home"]:
        adv.append("Playing at home")
    else:
        dis.append("Playing on the road")
    if info["rest"] is not None:
        if info["rest"] <= 1:
            dis.append("Second game in two nights")
        elif info["rest"] >= 3:
            adv.append(f"{info['rest'] - 1} days off before this game")
    if info["rating"] is not None and opp_info["rating"] is not None:
        d = info["rating"] - opp_info["rating"]
        if d >= 2:
            adv.append(f"Stronger team on season margin ({fnum(info['rating'])} vs {fnum(opp_info['rating'])})")
        elif d <= -2:
            dis.append(f"Weaker team on season margin ({fnum(info['rating'])} vs {fnum(opp_info['rating'])})")
    if info["l10"] is not None:
        if info["l10"] >= 4:
            adv.append(f"Averaging {fnum(info['l10'])} points margin over last 10")
        elif info["l10"] <= -4:
            dis.append(f"Averaging {fnum(info['l10'])} points margin over last 10")
    if info["inj"] >= 1.5:
        names = ", ".join(i["name"] for i in info["inj_items"] if i["level"] in ("Out", "Doubtful"))
        dis.append("Short-handed" + (f": {names}" if names else ""))
    elif opp_info["inj"] >= 1.5 and info["inj"] < 0.5:
        adv.append("Healthier than the opponent")
    rec = info["road_rec"] if not info["is_home"] else info["home_rec"]
    wp = win_pct(rec)
    if wp is not None and info["is_home"] and wp >= 0.7:
        adv.append(f"Strong at home ({rec})")
    if wp is not None and not info["is_home"] and wp <= 0.3:
        dis.append(f"Struggles on the road ({rec})")
    return {"adv": adv, "dis": dis}


def build_game(ev, ctx):
    g = parse_event(ev)
    home, away = g["home"], g["away"]
    st_h, st_a = ctx["standings"].get(home["id"]), ctx["standings"].get(away["id"])
    sch_h = load_schedule(home["id"], ctx["season"])
    sch_a = load_schedule(away["id"], ctx["season"])
    r_h, l10_h = team_rating(st_h, sch_h)
    r_a, l10_a = team_rating(st_a, sch_a)
    rest_h, rest_a = rest_info(sch_h, g["start"]), rest_info(sch_a, g["start"])
    inj_h, items_h = injury_penalty(ctx["injuries"].get(home["id"], []), home["leaders"])
    inj_a, items_a = injury_penalty(ctx["injuries"].get(away["id"], []), away["leaders"])

    model = None
    if r_h is not None and r_a is not None:
        parts = {"rating": round(r_h - r_a, 2), "home_court": HOME_COURT,
                 "rest": round(rest_effect(rest_h) - rest_effect(rest_a), 2),
                 "injuries": round(inj_a - inj_h, 2)}
        margin = sum(parts.values())
        model = {"spread": round(-margin, 1), "p_home": round(phi(margin / GAME_SD), 3), "parts": parts}

    books, probs = {}, {}
    eb = espn_book(g["odds"], home["abbr"])
    total = None
    if eb:
        provider, spread, total, prob = eb
        if spread is not None:
            books[provider] = spread
        if prob is not None:
            probs[provider] = round(prob, 3)
    for (h_full, a_full), b in ctx["odds_api"].items():
        if h_full == home["full"] and a_full == away["full"]:
            books.update(b)
    markets = {}
    k = kalshi_for_game(g, ctx["kalshi"])
    if k is not None:
        markets["Kalshi"] = k
    pm = poly_for_game(g, ctx["poly"])
    links = {}
    if pm:
        if pm["spread"] is not None:
            markets["Polymarket"] = pm["spread"]
        if pm["home_prob"] is not None:
            probs["Polymarket"] = round(pm["home_prob"], 3)
        links["polymarket"] = pm["url"]

    # Head to head, most recent first (this season and last)
    h2h = []
    for season in (ctx["season"], ctx["season"] - 1):
        for x in reversed(load_schedule(home["id"], season)):
            if x["opp"] == away["id"]:
                hp, ap = x["pts"], x["opp_pts"]
                winner = home if hp > ap else away
                loser = away if hp > ap else home
                date = to_dt(x["date"]).astimezone(ET).strftime("%b %-d, %Y")
                h2h.append(f"{winner['name']} {int(max(hp, ap))}–{int(min(hp, ap))} "
                           f"over {loser['name']} ({date})")
    h2h = h2h[:3]

    infos = {}
    for key, team, rest, rating, l10, inj, items in (
            ("home", home, rest_h, r_h, l10_h, inj_h, items_h),
            ("away", away, rest_a, r_a, l10_a, inj_a, items_a)):
        infos[key] = {"is_home": key == "home", "rest": rest, "rating": rating, "l10": l10,
                      "inj": inj, "inj_items": items, "home_rec": team["home_rec"],
                      "road_rec": team["road_rec"]}
    edges = {"home": build_edges(home, away, infos["home"], infos["away"]),
             "away": build_edges(away, home, infos["away"], infos["home"])}

    def team_out(t):
        return {k: t[k] for k in ("abbr", "name", "full", "record", "home_rec", "road_rec")}

    return {
        "id": g["id"], "start": g["start"], "state": g["state"],
        "home": team_out(home), "away": team_out(away),
        "model": model, "books": books, "markets": markets, "probs": probs,
        "total": total, "h2h": h2h, "links": links,
        "rest": {"home": rest_h, "away": rest_a},
        "injuries": {"home": [fmt_inj(i) for i in items_h], "away": [fmt_inj(i) for i in items_a]},
        "edges": edges,
    }


# --------------------------------------------------------------------------
# Track record
# --------------------------------------------------------------------------
def update_track_record(games, season):
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    path = os.path.join(ROOT, "data", "predictions.json")
    try:
        with open(path) as f:
            preds = json.load(f)
    except (OSError, ValueError):
        preds = {}
    for g in games:
        if g["state"] == "pre" and g["model"]:
            vals = list(g["books"].values()) + list(g["markets"].values())
            preds[g["id"]] = {
                "start": g["start"], "home": g["home"]["abbr"], "away": g["away"]["abbr"],
                "model": g["model"]["spread"],
                "market": round(sum(vals) / len(vals), 2) if vals else None,
                "book": next(iter(g["books"].values()), None),
                "margin": preds.get(g["id"], {}).get("margin")}
    # Grade finished games from the last few days
    now = datetime.now(ET)
    for d in range(0, 4):
        day = (now - timedelta(days=d)).strftime("%Y%m%d")
        data = j(f"{ESPN}/scoreboard?dates={day}")
        for ev in (data or {}).get("events", []):
            p = preds.get(ev["id"])
            if not p or not ev["status"]["type"].get("completed"):
                continue
            comps = ev["competitions"][0]["competitors"]
            hs = next((num(c.get("score")) for c in comps if c["homeAway"] == "home"), None)
            as_ = next((num(c.get("score")) for c in comps if c["homeAway"] == "away"), None)
            if hs is not None and as_ is not None:
                p["margin"] = hs - as_
    cutoff = (now - timedelta(days=120)).isoformat()
    preds = {k: v for k, v in preds.items() if v["start"] >= cutoff[:10]}
    with open(path, "w") as f:
        json.dump(preds, f, indent=1, sort_keys=True)

    graded = [p for p in preds.values() if p.get("margin") is not None]
    rec = {"games": len(graded)}
    if graded:
        rec["model_mae"] = round(sum(abs(p["model"] + p["margin"]) for p in graded) / len(graded), 2)
        withm = [p for p in graded if p["market"] is not None]
        if withm:
            rec["market_mae"] = round(sum(abs(p["market"] + p["margin"]) for p in withm) / len(withm), 2)
            rec["market_games"] = len(withm)
        rec["model_winner_pct"] = round(sum(1 for p in graded if (p["model"] < 0) == (p["margin"] > 0)) / len(graded), 3)
    return rec


# --------------------------------------------------------------------------
def main():
    events, season = load_scoreboard()
    upcoming = [e for e in events if not e["status"]["type"].get("completed")]
    log(f"{len(upcoming)} upcoming/in-progress games, season {season}")
    ctx = {"season": season, "standings": load_standings(), "injuries": load_injuries(),
           "poly": load_polymarket(), "kalshi": load_kalshi()}
    ctx["odds_api"], remaining = load_odds_api()
    if not ctx["standings"]:
        raise RuntimeError("Standings came back empty; keeping the previous data")
    games = []
    for ev in upcoming:
        try:
            games.append(build_game(ev, ctx))
        except Exception as e:  # noqa: BLE001 - one bad game must not sink the run
            log(f"WARN skipped {ev.get('shortName')}: {e!r}")
    games.sort(key=lambda g: g["start"])
    record = update_track_record(games, season)
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "season": season,
        "sources": {"kalshi_markets": sum(len(v) for v in ctx["kalshi"].values()),
                    "polymarket_games": len(ctx["poly"]),
                    "odds_api": bool(os.environ.get("ODDS_API_KEY")),
                    "odds_api_requests_left": remaining},
        "constants": {"home_court": HOME_COURT, "back_to_back": BACK_TO_BACK,
                      "game_sd": GAME_SD},
        "track_record": record,
        "games": games,
    }
    with open(os.path.join(ROOT, "docs", "data.json"), "w") as f:
        json.dump(out, f, indent=1)
    covered = sum(1 for g in games if g["markets"])
    log(f"Wrote {len(games)} games; {covered} have prediction-market lines; "
        f"{sum(1 for g in games if g['books'])} have sportsbook lines")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        log(f"FAILED: {e!r}")
        sys.exit(1)
