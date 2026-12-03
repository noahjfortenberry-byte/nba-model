#!/usr/bin/env python3
"""Fetch NBA data, run the model, and write docs/data.json.

Sources (all free, no key needed):
  - ESPN:      schedule, DraftKings lines, standings, team schedules, injuries
  - Kalshi:    prediction-market "wins by over N points" contracts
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import players as pl  # noqa: E402
import ratings as rt  # noqa: E402

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_V2 = "https://site.api.espn.com/apis/v2/sports/basketball/nba"
ESPN_COMMON = "https://site.api.espn.com/apis/common/v3/sports/basketball/nba"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
ODDS = "https://api.the-odds-api.com/v4"

ET = ZoneInfo("America/New_York")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAYS_AHEAD = 3  # today plus the next two days

# Model constants (points)
HOME_COURT = 2.3
BACK_TO_BACK = -2.0
EXTRA_REST = 0.5  # 3+ days off
GAME_SD = 12.5  # chosen by minimizing Brier score on four seasons of games
LIVE_SD = 13.0
TOTAL_INJURY_SHARE = 0.25  # share of injury points assumed to come out of scoring (unvalidated)
ODDS_TTL = 100 * 60
BLEND_DEFAULT = 0.3  # weight on the market in the best estimate until enough games are graded  # standard deviation of an NBA game margin
STATUS_WEIGHT = {"Out": 1.0, "Doubtful": 0.75, "Questionable": 0.35,
                 "Day-to-day": 0.3, "Probable": 0.1}
SEVERITY = ["Out", "Doubtful", "Questionable", "Day-to-day", "Probable"]

ALIASES = {"NY": "NYK", "GS": "GSW", "UTAH": "UTA", "SA": "SAS", "NO": "NOP",
           "WSH": "WAS", "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


def log(msg):
    print(msg, flush=True)


def code(abbr):
    a = (abbr or "").upper()
    return ALIASES.get(a, a)


def http_json(url, tries=3, timeout=25):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=BROWSER_HEADERS)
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
    provider = ((odds.get("provider") or {}).get("displayName") or "DraftKings").replace(" ", "")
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
                "abbr": code(e["team"].get("abbreviation", "")),
                "gp": w + l, "wins": w, "losses": l,
                "diff": num(s.get("differential"), 0.0),
                "pf": num(s.get("avgPointsFor")), "pa": num(s.get("avgPointsAgainst")),
                "home": (s.get("Home") or {}).get("displayValue"),
                "road": (s.get("Road") or {}).get("displayValue"),
                "l10": (s.get("Last Ten Games") or {}).get("displayValue")}
    return out


CACHE_PATH = os.path.join(ROOT, "data", "cache.json")
CURRENT_SEASON = [0]
_cache = {}


def load_cache():
    try:
        with open(CACHE_PATH) as f:
            _cache.update(json.load(f))
    except (OSError, ValueError):
        pass


def save_cache():
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    with open(CACHE_PATH, "w") as f:
        json.dump(_cache, f)


def load_schedule(tid, season):
    """Completed games for a team. Cached so frequent runs stay light:
    the current season for 2 hours, past seasons for 30 days."""
    key = f"{tid}:{season}"
    ttl = 2 * 3600 if season >= CURRENT_SEASON[0] else 30 * 86400
    hit = _cache.get(key)
    if hit and time.time() - hit["t"] < ttl:
        return hit["games"]
    games = fetch_schedule(tid, season)
    if games is None:
        return hit["games"] if hit else []
    _cache[key] = {"t": time.time(), "games": games}
    return games


def fetch_schedule(tid, season):
    """Completed games for one team-season straight from ESPN (None if the request failed)."""
    data = j(f"{ESPN}/teams/{tid}/schedule?season={season}")
    if data is None:
        return None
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
    return games


HISTORY_YEARS = 4          # past seasons kept beyond last season, for tuning and testing
HISTORY_BUDGET = 90        # seconds of downloading per run until the history is complete


def collect_history(team_ids, season, path=None, budget=HISTORY_BUDGET):
    """One-time download of older seasons (saved to data/history.json, never refetched).
    Resumes across runs if it cannot finish within the time budget."""
    path = path or os.path.join(ROOT, "data", "history.json")
    try:
        with open(path) as f:
            hist = json.load(f)
    except (OSError, ValueError):
        hist = {"done": False, "seasons": {}}
    if hist.get("done"):
        return hist
    started = time.time()
    wanted = [(str(sn), str(t)) for sn in range(season - 1 - HISTORY_YEARS, season - 1) for t in team_ids]
    missing = [(sn, t) for sn, t in wanted if t not in hist["seasons"].get(sn, {})]
    for sn, t in missing:
        if time.time() - started > budget:
            break
        games = fetch_schedule(t, int(sn))
        if games is not None:
            hist["seasons"].setdefault(sn, {})[t] = games
    hist["done"] = all(t in hist["seasons"].get(sn, {}) for sn, t in wanted)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(hist, f, separators=(",", ":"))
    log(f"History: {sum(len(v) for v in hist['seasons'].values())}/{len(wanted)} team-seasons, done={hist['done']}")
    return hist


def load_players():
    """Per-player value estimates from ESPN season stats (one request)."""
    data = j(f"{ESPN_COMMON}/statistics/byathlete?region=us&lang=en&contentorg=espn&isqualified=false"
             f"&page=1&limit=700&sort=general.avgMinutes%3Adesc&season={CURRENT_SEASON[0]}&seasontype=2")
    return pl.build_values(pl.parse_byathlete(data)) if data else {}


def load_summary(event_id):
    """ESPN's own matchup predictor, ATS records and season series."""
    data = j(f"{ESPN}/summary?event={event_id}")
    out = {}
    if not data:
        return out
    try:
        pred = data.get("predictor") or {}
        hp = num((pred.get("homeTeam") or {}).get("gameProjection"))
        if hp is not None:
            out["bpi_home"] = hp / 100.0
    except (AttributeError, TypeError):
        pass
    try:
        ats = []
        for t in data.get("againstTheSpread", []):
            recs = t.get("records") or []
            txt = next((r.get("summary") for r in recs if r.get("type") in ("ats", "total", None) and r.get("summary")), None)
            ats.append({"team": (t.get("team") or {}).get("abbreviation"), "ats": txt})
        out["ats"] = ats
    except (AttributeError, TypeError):
        pass
    try:
        ss = data.get("seasonseries") or []
        if ss:
            out["series"] = ss[0].get("summary") or ss[0].get("description")
    except (AttributeError, TypeError, IndexError):
        pass
    return out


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
            try:
                age = (datetime.now(timezone.utc) - to_dt(i["date"])).days
            except (KeyError, ValueError, TypeError):
                age = None
            items.append({"name": ath.get("displayName", "Unknown"), "id": aid, "level": level,
                          "detail": ((i.get("details") or {}).get("type") or "").lower(),
                          "age_days": age})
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


def kalshi_price(m):
    """Mid-price of a Kalshi YES contract in dollars, or None."""
    try:
        bid = float(m.get("yes_bid_dollars") or 0)
        ask = float(m.get("yes_ask_dollars") or 0)
        last = float(m.get("last_price_dollars") or 0)
    except ValueError:
        return None
    if bid > 0 and ask > 0 and ask - bid <= 0.15:
        return (bid + ask) / 2
    return last if last > 0 else None


def kalshi_markets(series):
    markets, cursor = [], None
    for _ in range(10):
        url = f"{KALSHI}/markets?series_ticker={series}&status=open&limit=1000"
        if cursor:
            url += f"&cursor={cursor}"
        d = j(url)
        if not d:
            break
        markets += d.get("markets", [])
        cursor = d.get("cursor")
        if not cursor:
            break
    return markets


def load_kalshi_ml():
    """(away, home) -> {date: {team_code: win_price}}"""
    out = {}
    for m in kalshi_markets("KXNBAGAME"):
        mm = re.match(r"^KXNBAGAME-(\d{2})([A-Z]{3})(\d{2})([A-Z]{6})-([A-Z]+)$", m.get("ticker", ""))
        if not mm or mm[2] not in MONTHS:
            continue
        p = kalshi_price(m)
        if p is None:
            continue
        date = datetime(2000 + int(mm[1]), MONTHS[mm[2]], int(mm[3])).date()
        out.setdefault((code(mm[4][:3]), code(mm[4][3:])), {}).setdefault(date, {})[code(mm[5])] = p
    return out


def kalshi_ml_for_game(g, kml):
    by_date = kml.get((g["away"]["code"], g["home"]["code"]))
    if not by_date:
        return None
    gdate = to_dt(g["start"]).astimezone(ET).date()
    best = min(by_date, key=lambda d: abs((d - gdate).days))
    if abs((best - gdate).days) > 1:
        return None
    prices = by_date[best]
    ph, pa = prices.get(g["home"]["code"]), prices.get(g["away"]["code"])
    if ph is None or pa is None or ph + pa <= 0:
        return None
    return ph / (ph + pa)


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
    # The free plan allows about 500 requests a month, so reuse results for 100 minutes.
    hit = _cache.get("odds_api")
    if hit and time.time() - hit["t"] < ODDS_TTL:
        return {(h, a): b for h, a, b in hit["rows"]}, hit.get("remaining")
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
    if data is not None:
        _cache["odds_api"] = {"t": time.time(), "remaining": remaining,
                              "rows": [[h, a, bk] for (h, a), bk in out.items()]}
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
        # Long-term absences are already reflected in recent results, so count them half.
        if (it.get("age_days") or 0) > 21 and it["level"] in ("Out", "Doubtful"):
            mult *= 0.5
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


def injury_impact(items, pvals, leaders):
    """Player-level injury cost in margin points. Uses each player's estimated
    value when known; otherwise falls back to the leader-based guess."""
    total, shown, key = 0.0, [], []
    fallback_items = []
    for it in items:
        mult = STATUS_WEIGHT.get(it["level"])
        if mult is None:
            continue
        if (it.get("age_days") or 0) > 21 and it["level"] in ("Out", "Doubtful"):
            mult *= 0.5
        pv = pvals.get(it["id"]) if it["id"] else None
        shown.append(it)
        if pv is not None:
            cost = pv["value"] * mult
            total += cost
            if cost >= 0.4:
                key.append({"name": it["name"], "level": it["level"], "points": round(cost, 1),
                            "ppg": pv["ppg"], "mpg": pv["mpg"]})
        else:
            fallback_items.append(it)
    if fallback_items:
        extra, _ = injury_penalty(fallback_items, leaders)
        total += extra
    shown.sort(key=lambda i: SEVERITY.index(i["level"]) if i["level"] in SEVERITY else 9)
    key.sort(key=lambda k: -k["points"])
    return min(total, 12.0), shown, key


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
    inj_h, items_h, key_h = injury_impact(ctx["injuries"].get(home["id"], []), ctx["pvals"], home["leaders"])
    inj_a, items_a, key_a = injury_impact(ctx["injuries"].get(away["id"], []), ctx["pvals"], away["leaders"])

    # Strength: opponent-adjusted when we have the league's results, else simple margin
    strength = ctx.get("strength") or {}
    S = strength.get("teams", {})
    adjusted = home["id"] in S and away["id"] in S
    hca = strength.get("hca", HOME_COURT) if adjusted else HOME_COURT
    hca = max(1.0, min(4.0, hca))
    if adjusted:
        rating_diff = S[home["id"]]["net"] - S[away["id"]]["net"]
    elif r_h is not None and r_a is not None:
        rating_diff = r_h - r_a
    else:
        rating_diff = None

    # Schedule spots (rest, density, travel, altitude), with fitted weights
    spots = {"home": [], "away": []}
    sched_effect = None
    if ctx.get("team_lists") and home["id"] in ctx["team_lists"] and away["id"] in ctx["team_lists"]:
        try:
            feats = {}
            for key, team, opp in (("home", home, away), ("away", away, home)):
                lst = list(ctx["team_lists"][team["id"]])
                lst = [x for x in lst if x["date"] < g["start"]]
                lst.append({"date": g["start"], "opp": opp["id"], "home": key == "home"})
                feats[key] = rt.team_features(lst, len(lst) - 1, team["id"], ctx["loc"])
            vec = rt.game_vector(feats["home"], feats["away"], rt.ALTITUDE.get(home["abbr"], 0.0))
            sched_effect = sum(b * x for b, x in zip(ctx["effects"], vec))
            spots["home"] = rt.describe_spots(feats["home"], True, home["abbr"])
            spots["away"] = rt.describe_spots(feats["away"], False, home["abbr"])
        except (KeyError, IndexError, ValueError):
            sched_effect = None
    if sched_effect is None:
        sched_effect = rest_effect(rest_h) - rest_effect(rest_a)

    model = None
    totals = None
    if rating_diff is not None:
        scale = ctx.get("inj_scale", 1.0)
        inj_raw = inj_a - inj_h
        parts = {"rating": round(rating_diff, 2), "home_court": round(hca, 2),
                 "rest": round(sched_effect, 2), "injuries": round(inj_raw * scale, 2)}
        margin = sum(parts.values())
        sd = ctx.get("game_sd", GAME_SD)
        model = {"spread": round(-margin, 1), "p_home": round(phi(margin / sd), 3), "parts": parts,
                 "base_margin": round(margin - inj_raw * scale, 2), "inj_raw": round(inj_raw, 2),
                 "inj_scale": round(scale, 2)}
        if adjusted:
            tstr = ctx.get("totals_strength") or strength
            mu = tstr["mu"]
            sh, sa = tstr["teams"].get(home["id"], S[home["id"]]), tstr["teams"].get(away["id"], S[away["id"]])
            raw_total = 2 * mu + sh["off"] + sa["def"] + sa["off"] + sh["def"]
            # points lost from missing players show up partly as lower scoring
            totals = round(raw_total - TOTAL_INJURY_SHARE * (inj_h + inj_a), 1)
            model["total_raw"] = totals
            totals = round(totals - ctx.get("total_adj", 0.0), 1)
            model["total"] = totals
            model["strength"] = {"home": {k: round(v, 1) for k, v in sh.items()},
                                 "away": {k: round(v, 1) for k, v in sa.items()}}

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
    links = {}
    kp = kalshi_ml_for_game(g, ctx["kalshi_ml"])
    if kp is not None:
        probs["Kalshi"] = round(kp, 3)
    summary = load_summary(g["id"]) if g["state"] == "pre" else {}
    if summary.get("bpi_home") is not None:
        probs["ESPN BPI"] = round(summary["bpi_home"], 3)

    # Head to head, most recent first (this season and last)
    h2h = []
    for season in (ctx["season"], ctx["season"] - 1):
        if len(h2h) >= 3:
            break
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
        "context": {"spots": spots, "key_out": {"home": key_h, "away": key_a},
                    "ats": summary.get("ats"), "series": summary.get("series")},
        "rest": {"home": rest_h, "away": rest_a},
        "injuries": {"home": [fmt_inj(i) for i in items_h], "away": [fmt_inj(i) for i in items_a]},
        "edges": edges,
    }


# --------------------------------------------------------------------------
# Track record
# --------------------------------------------------------------------------
def live_prob(pre_margin, margin, period, clock, sd=LIVE_SD):
    """Home win chance mid-game: pregame margin and current margin, weighted by time left."""
    c = clock_seconds(clock)
    sec = (4 - period) * 720 + c if period <= 4 else c
    rem = max(sec / 2880.0, 0.004)
    return phi((margin + pre_margin * rem) / (sd * math.sqrt(rem)))


def clock_seconds(c):
    c = str(c or "0")
    try:
        if ":" in c:
            m, sec = c.split(":")
            return int(m) * 60 + float(sec)
        return float(c)
    except ValueError:
        return 0.0


def load_live(event_id):
    """Current period, clock, margin and ESPN's live home win chance for one game."""
    data = j(f"{ESPN}/summary?event={event_id}")
    plays = (data or {}).get("plays") or []
    if not plays:
        return None
    last = plays[-1]
    try:
        wp = (data.get("winprobability") or [{}])[-1].get("homeWinPercentage")
        return {"period": int(last["period"]["number"]), "clock": last["clock"]["displayValue"],
                "margin": float(last["homeScore"]) - float(last["awayScore"]), "espn": wp}
    except (KeyError, TypeError, ValueError):
        return None


def total_adjustment(preds, k=30.0):
    """Bias of the model's projected totals versus actual totals, shrunk until there are enough games."""
    rows = [p for p in preds.values() if p.get("tot") is not None and p.get("atot") is not None]
    if len(rows) < 10:
        return 0.0
    bias = sum(p["tot"] - p["atot"] for p in rows) / len(rows)
    return round(bias * len(rows) / (len(rows) + k), 2)


def brier(pairs):
    return round(sum((p - o) ** 2 for p, o in pairs) / len(pairs), 4) if pairs else None


def paper_trade(withm, totals_rows):
    """Pretend-bet every game where the model differs from the last market line by at least
    `thr` points, at standard -110 prices (win +0.909 units, loss -1, push 0)."""
    out = {}

    def tally(rows):
        w = l = 0
        for side_win in rows:
            if side_win > 0:
                w += 1
            elif side_win < 0:
                l += 1
        n = w + l
        return {"bets": n, "wins": w, "pct": round(w / n, 3) if n else None,
                "roi": round((w * 100 / 110 - l) / n, 3) if n else None}

    for thr in (1.5, 3.0, 5.0):
        rows = []
        for p in withm:
            gap = p["market"] - p["model"]      # >0: model likes the home side more than the market
            if abs(gap) < thr:
                continue
            home_cover = p["margin"] + p["market"]   # >0 home covers
            rows.append(home_cover if gap > 0 else -home_cover)
        if rows:
            out[f"spread_{thr:g}"] = tally(rows)
    for thr in (3.0, 6.0):
        rows = []
        for p in totals_rows:
            if p.get("mtot") is None:
                continue
            gap = p["tot"] - p["mtot"]       # >0: model says over
            if abs(gap) < thr:
                continue
            over = p["atot"] - p["mtot"]
            rows.append(over if gap > 0 else -over)
        if rows:
            out[f"total_{thr:g}"] = tally(rows)
    return out


def summarize_record(preds):
    """All track-record measures from saved predictions."""
    graded = [p for p in preds.values() if p.get("margin") is not None]
    rec = {"games": len(graded)}
    if not graded:
        return rec
    rec["model_mae"] = round(sum(abs(p["model"] + p["margin"]) for p in graded) / len(graded), 2)
    withm = [p for p in graded if p["market"] is not None]
    if withm:
        rec["market_mae"] = round(sum(abs(p["market"] + p["margin"]) for p in withm) / len(withm), 2)
        rec["market_games"] = len(withm)
    sc = fit_injury_scale(graded)
    if sc is not None:
        rec["injury_scale"] = sc
    bw = tune_blend(graded)
    if bw is not None:
        rec["blend_weight"] = bw
    rec["model_winner_pct"] = round(sum(1 for p in graded if (p["model"] < 0) == (p["margin"] > 0)) / len(graded), 3)
    # Win-probability quality (lower Brier is better; always saying 50% scores 0.25)
    wp = [p for p in graded if p.get("p") is not None]
    if wp:
        rec["brier_model"] = brier([(p["p"], 1.0 if p["margin"] > 0 else 0.0) for p in wp])
        both = [p for p in wp if p.get("mp") is not None]
        if both:
            rec["brier_market"] = brier([(p["mp"], 1.0 if p["margin"] > 0 else 0.0) for p in both])
            rec["brier_model_same_games"] = brier([(p["p"], 1.0 if p["margin"] > 0 else 0.0) for p in both])
            rec["brier_games"] = len(both)
        bins = []
        for lo, hi in ((0, .35), (.35, .5), (.5, .65), (.65, 1.01)):
            rows = [p for p in wp if lo <= p["p"] < hi]
            if rows:
                bins.append({"lo": lo, "hi": min(hi, 1.0), "n": len(rows),
                             "pred": round(sum(p["p"] for p in rows) / len(rows), 3),
                             "actual": round(sum(1 for p in rows if p["margin"] > 0) / len(rows), 3)})
        rec["calibration"] = bins
    # Did the market line move toward the model after we first saw it?
    mv = [p for p in graded if p.get("m0") is not None and p["market"] is not None and p["market"] != p["m0"]
          and p["model"] != p["m0"]]
    if mv:
        toward = [p for p in mv if (p["market"] - p["m0"]) * (p["model"] - p["m0"]) > 0]
        rec["line_move"] = {"moved": len(mv), "toward_model": len(toward),
                            "avg_points": round(sum(abs(p["market"] - p["m0"]) * (1 if p in toward else -1) for p in mv) / len(mv), 2)}
    # The games that matter: where model and market disagree most
    dis = [p for p in withm if abs(p["model"] - p["market"]) >= 3.0]
    if dis:
        rec["disagree"] = {"games": len(dis),
                           "model_mae": round(sum(abs(p["model"] + p["margin"]) for p in dis) / len(dis), 2),
                           "market_mae": round(sum(abs(p["market"] + p["margin"]) for p in dis) / len(dis), 2),
                           "model_closer": sum(1 for p in dis if abs(p["model"] + p["margin"]) < abs(p["market"] + p["margin"]))}
    tt = [p for p in graded if p.get("tot") is not None and p.get("atot") is not None]
    if tt:
        mt = [p for p in tt if p.get("mtot") is not None]
        rec["totals"] = {"games": len(tt), "model_mae": round(sum(abs(p["tot"] - p["atot"]) for p in tt) / len(tt), 2),
                         "model_bias": round(sum(p["tot"] - p["atot"] for p in tt) / len(tt), 2)}
        if mt:
            rec["totals"]["market_mae"] = round(sum(abs(p["mtot"] - p["atot"]) for p in mt) / len(mt), 2)
            rec["totals"]["market_games"] = len(mt)
    paper = paper_trade(withm, tt)
    if paper:
        rec["paper"] = paper
    # Live model versus ESPN's live win probability, by period
    live = {}
    for p in graded:
        won = 1.0 if p["margin"] > 0 else 0.0
        for per, v in (p.get("live") or {}).items():
            if v.get("m") is None or v.get("e") is None:
                continue
            d = live.setdefault(per, {"n": 0, "m": 0.0, "e": 0.0})
            d["n"] += 1
            d["m"] += (v["m"] - won) ** 2
            d["e"] += (v["e"] - won) ** 2
    if live:
        rec["live"] = {per: {"games": d["n"], "model_brier": round(d["m"] / d["n"], 4), "espn_brier": round(d["e"] / d["n"], 4)}
                       for per, d in sorted(live.items())}
    return rec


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
            prev = preds.get(g["id"], {})
            preds[g["id"]] = {
                "start": g["start"], "home": g["home"]["abbr"], "away": g["away"]["abbr"],
                "model": g["model"]["spread"],
                "market": round(sum(vals) / len(vals), 2) if vals else None,
                "book": next(iter(g["books"].values()), None),
                "bk": dict(g["books"]), "mk": dict(g["markets"]),  # last lines seen before tip-off (the closing lines)
                "pr": dict(g["probs"]),
                "base": g["model"].get("base_margin"), "inj": g["model"].get("inj_raw"),
                "p": g["model"]["p_home"], "tot": g["model"].get("total_raw"), "mtot": g.get("total"),
                "mp": (round(sum(pv) / len(pv), 3) if (pv := [v for k, v in g["probs"].items() if k in ("DraftKings", "Kalshi")]) else None),
                "m0": prev.get("m0") if prev.get("m0") is not None else (round(sum(vals) / len(vals), 2) if vals else None),
                "live": prev.get("live", {}),
                "margin": prev.get("margin"), "atot": prev.get("atot")}
    # Live samples (end of each period is the last sample taken in it)
    for g in games:
        p = preds.get(g["id"])
        if g["state"] != "in" or not p:
            continue
        lv = load_live(g["id"])
        if lv:
            key = str(lv["period"]) if lv["period"] <= 4 else "OT"
            p.setdefault("live", {})[key] = {
                "m": round(live_prob(-p["model"], lv["margin"], lv["period"], lv["clock"]), 3), "e": lv["espn"]}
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
                p["atot"] = hs + as_
    cutoff = (now - timedelta(days=800)).isoformat()
    preds = {k: v for k, v in preds.items() if v["start"] >= cutoff[:10]}
    with open(path, "w") as f:
        json.dump(preds, f, indent=1, sort_keys=True)

    rec = summarize_record(preds)
    return rec


# --------------------------------------------------------------------------
def fit_league(standings, season):
    """Fit team strength and schedule effects from every team's results."""
    out = {"strength": None, "team_lists": None, "effects": None, "loc": {}, "game_sd": GAME_SD, "league": None,
           "totals_strength": None}
    try:
        schedules = {}
        for tid in standings:
            for sn in (season, season - 1):
                lst = load_schedule(tid, sn)
                if lst:
                    schedules[(tid, sn)] = lst
        games = rt.unique_games(schedules)
        if len(games) < 100:
            return out
        today = datetime.now(timezone.utc)
        strength = rt.fit_strength(games, season, today)
        # Totals move faster than margins (pace and scoring trends), so they get their own ratings
        totals_strength = rt.fit_strength(games, season, today, k0=6.0, halflife=20.0, carry=0.5)
        code_of = {tid: s["abbr"] for tid, s in standings.items()}
        loc = {tid: rt.COORDS[c] for tid, c in code_of.items() if c in rt.COORDS}
        team_lists = rt.build_team_lists(schedules)
        beta, sd_resid, rows = rt.fit_effects(games, strength, team_lists, loc, code_of)
        out.update({"strength": strength, "totals_strength": totals_strength, "team_lists": team_lists, "effects": beta, "loc": loc,
                    "game_sd": GAME_SD})
        out["league"] = {
            "games_used": len(games), "home_court": round(strength["hca"], 2),
            "avg_points": round(strength["mu"], 1), "residual_sd": round(sd_resid, 2),
            "effects": {n: round(b, 2) for n, b in zip(rt.FEATURES, beta)},
            "teams": {code_of[t]: {k: round(v, 1) for k, v in d.items()}
                      for t, d in strength["teams"].items() if t in code_of}}
    except Exception as e:  # noqa: BLE001 - fall back to the simple model
        log(f"WARN ratings fit failed: {e!r}")
    return out


ALERT_GAP = 3.0       # model-versus-market gap (points) that triggers an alert
ALERT_PLAYER = 2.0    # estimated points a missing player must be worth to trigger an alert


def update_alerts(games, path=None, now=None, notify=True):
    """Detect new big gaps and key-player absences. Keeps a log in data/alerts.json
    so each event fires once. The first run only records the current state."""
    path = path or os.path.join(ROOT, "data", "alerts.json")
    now = now or datetime.now(timezone.utc)
    try:
        with open(path) as f:
            state = json.load(f)
        first = False
    except (OSError, ValueError):
        state, first = {"seen": [], "log": []}, True
    seen = set(state["seen"])
    new = []
    for g in games:
        if g["state"] != "pre":
            continue
        label = f"{g['away']['abbr']} @ {g['home']['abbr']}"
        vals = list(g["books"].values()) + list(g["markets"].values())
        if g["model"] and vals:
            gap = g["model"]["spread"] - sum(vals) / len(vals)
            key = f"gap:{g['id']}"
            if abs(gap) >= ALERT_GAP and key not in seen:
                side = g["away"]["name"] if gap > 0 else g["home"]["name"]
                new.append((key, "gap", f"{label}: model likes {side} by {abs(gap):.1f} points more than the market"))
        for side in ("home", "away"):
            for k in (g.get("context") or {}).get("key_out", {}).get(side, []):
                if k["points"] >= ALERT_PLAYER and k["level"] in ("Out", "Doubtful"):
                    key = f"inj:{g['id']}:{k['name']}:{k['level']}"
                    if key not in seen:
                        new.append((key, "injury", f"{label}: {k['name']} is {k['level'].lower()} "
                                    f"(worth about {k['points']:.1f} points)"))
    for key, kind, text in new:
        seen.add(key)
        if not first:
            state["log"].append({"t": now.isoformat(timespec="seconds"), "kind": kind, "text": text})
            if notify:
                push_notification(text)
    cutoff = (now - timedelta(days=2)).isoformat()
    state["log"] = [a for a in state["log"] if a["t"] >= cutoff][-50:]
    state["seen"] = sorted(seen)[-2000:]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(state, f)
    recent = (now - timedelta(hours=24)).isoformat()
    return [a for a in state["log"] if a["t"] >= recent][-12:][::-1]


def push_notification(text):
    """Optional phone alert through ntfy.sh. Set the NTFY_TOPIC secret to turn it on."""
    topic = os.environ.get("NTFY_TOPIC")
    if not topic:
        return
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=text.encode("utf-8"),
                                     headers={"Title": "NBA model alert"}, method="POST")
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:  # noqa: BLE001 - alerts must never break the run
        log(f"WARN notification failed: {e!r}")


def add_blend(games, record):
    """Best estimate: model blended with the market average. The weight is
    refit from graded games once there are enough, otherwise BLEND_DEFAULT."""
    w = record.get("blend_weight", BLEND_DEFAULT)
    for g in games:
        vals = list(g["books"].values()) + list(g["markets"].values())
        if g["model"] and vals:
            mkt = sum(vals) / len(vals)
            g["best"] = {"spread": round((1 - w) * g["model"]["spread"] + w * mkt, 1), "weight": round(w, 2)}


def read_predictions():
    try:
        with open(os.path.join(ROOT, "data", "predictions.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def fit_injury_scale(graded, lam=300.0, lo=0.5, hi=1.5):
    """How much to trust the injury estimates. Fits actual margin = base + scale * injuries
    on graded games, pulled toward 1.0 so a small sample cannot swing it far."""
    rows = [p for p in graded if p.get("base") is not None and p.get("inj") is not None]
    if len(rows) < 40:
        return None
    num_ = sum(p["inj"] * (p["margin"] - p["base"]) for p in rows) + lam
    den_ = sum(p["inj"] ** 2 for p in rows) + lam
    return round(max(lo, min(hi, num_ / den_)), 2)


def tune_blend(graded):
    """Pick the market weight (0..1) that minimizes error on graded games."""
    rows = [p for p in graded if p["market"] is not None]
    if len(rows) < 30:
        return None
    best, best_err = BLEND_DEFAULT, None
    for k in range(0, 21):
        w = k / 20
        err = sum(abs((1 - w) * p["model"] + w * p["market"] + p["margin"]) for p in rows) / len(rows)
        if best_err is None or err < best_err - 1e-9:
            best, best_err = w, err
    return round(best, 2)


def main():
    load_cache()
    events, season = load_scoreboard()
    CURRENT_SEASON[0] = season
    upcoming = [e for e in events if not e["status"]["type"].get("completed")]
    log(f"{len(upcoming)} upcoming/in-progress games, season {season}")
    ctx = {"season": season, "standings": load_standings(), "injuries": load_injuries(),
           "kalshi": load_kalshi(), "kalshi_ml": load_kalshi_ml()}
    ctx["odds_api"], remaining = load_odds_api()
    if not ctx["standings"]:
        raise RuntimeError("Standings came back empty; keeping the previous data")
    ctx["inj_scale"] = fit_injury_scale([p for p in read_predictions().values() if p.get("margin") is not None]) or 1.0
    ctx["total_adj"] = total_adjustment(read_predictions())
    try:
        collect_history(list(ctx["standings"]), season)
    except Exception as e:  # noqa: BLE001 - history is optional
        log(f"WARN history collection failed: {e!r}")
    ctx["pvals"] = load_players()
    ctx.update(fit_league(ctx["standings"], season))
    log(f"Ratings from {(ctx['strength'] or {}).get('n', 0)} games; player values for {len(ctx['pvals'])} players")
    games = []
    for ev in upcoming:
        try:
            games.append(build_game(ev, ctx))
        except Exception as e:  # noqa: BLE001 - one bad game must not sink the run
            log(f"WARN skipped {ev.get('shortName')}: {e!r}")
    games.sort(key=lambda g: g["start"])
    save_cache()
    record = update_track_record(games, season)
    add_blend(games, record)
    alerts = update_alerts(games)
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "season": season,
        "sources": {"kalshi_markets": sum(len(v) for v in ctx["kalshi"].values()),
                    "odds_api": bool(os.environ.get("ODDS_API_KEY")),
                    "odds_api_requests_left": remaining},
        "constants": {"home_court": HOME_COURT, "back_to_back": BACK_TO_BACK,
                      "game_sd": GAME_SD},
        "track_record": record,
        "league": ctx.get("league"),
        "alerts": alerts,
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
