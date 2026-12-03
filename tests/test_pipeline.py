"""End-to-end run of the pipeline against simulated ESPN and Kalshi responses."""
import json, os, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import update as u


def team(i, abbr, name):
    return {"id": str(i), "abbreviation": abbr, "displayName": f"City {name}", "name": name}


def sched(tid, opp, season_games=5):
    now = datetime.now(timezone.utc)
    evs = []
    for k in range(season_games):
        d = (now - timedelta(days=2 + 3 * k)).strftime("%Y-%m-%dT%H:%MZ")
        evs.append({"date": d, "competitions": [{"status": {"type": {"completed": True}},
            "competitors": [
                {"team": {"id": str(tid)}, "homeAway": "home", "score": {"value": 110 + k}},
                {"team": {"id": str(opp)}, "homeAway": "away", "score": {"value": 105}}]}]})
    return {"events": evs}


class Pipeline(unittest.TestCase):
    def test_full_run(self):
        start = (datetime.now(timezone.utc) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%MZ")
        ev = {"id": "900", "date": start, "shortName": "AAA @ BBB",
              "status": {"type": {"state": "pre", "completed": False}},
              "competitions": [{"odds": [{"provider": {"displayName": "Draft Kings"},
                    "pointSpread": {"home": {"close": {"line": "-3.5"}}},
                    "moneyline": {"home": {"close": {"odds": "-160"}}, "away": {"close": {"odds": "+135"}}},
                    "overUnder": 230.5}],
                "competitors": [
                    {"homeAway": "home", "team": team(2, "BBB", "Bees"), "records": [{"type": "total", "summary": "10-5"}],
                     "leaders": [{"name": "pointsPerGame", "leaders": [{"athlete": {"id": "7", "displayName": "Star"}, "displayValue": "26.0"}]}]},
                    {"homeAway": "away", "team": team(1, "AAA", "Ants"), "records": [{"type": "total", "summary": "7-8"}], "leaders": []}]}]}
        day = datetime.now(u.ET).strftime("%Y%m%d")

        def entry(tid, diff):
            stats = [{"name": "wins", "value": 10}, {"name": "losses", "value": 5}, {"name": "differential", "value": diff},
                     {"name": "Home", "displayValue": "6-1"}, {"name": "Road", "displayValue": "4-4"}]
            return {"team": {"id": str(tid)}, "stats": stats}
        standings = {"children": [{"standings": {"entries": [entry(1, -2.0), entry(2, 4.0)]}}]}
        injuries = {"injuries": [{"id": "2", "injuries": [{"status": "Out", "shortComment": "x", "date": datetime.now(timezone.utc).isoformat(),
                     "athlete": {"displayName": "Star", "links": [{"href": "https://espn.com/nba/player/_/id/7/star"}]}, "details": {"type": "Knee"}}]}]}
        d = datetime.now(u.ET).date()
        code_date = d.strftime("%y%b%d").upper()
        kal_sp = {"markets": [
            {"ticker": f"KXNBASPREAD-{code_date}AAABBB-BBB5", "floor_strike": 2.5, "yes_bid_dollars": "0.60", "yes_ask_dollars": "0.64"},
            {"ticker": f"KXNBASPREAD-{code_date}AAABBB-BBB6", "floor_strike": 4.5, "yes_bid_dollars": "0.44", "yes_ask_dollars": "0.48"}]}
        kal_ml = {"markets": [
            {"ticker": f"KXNBAGAME-{code_date}AAABBB-BBB", "yes_bid_dollars": "0.58", "yes_ask_dollars": "0.62"},
            {"ticker": f"KXNBAGAME-{code_date}AAABBB-AAA", "yes_bid_dollars": "0.40", "yes_ask_dollars": "0.44"}]}

        def fake(url):
            if "/scoreboard" in url:
                return {"leagues": [{"season": {"year": 2027}}], "events": [ev] if day in url else []}
            if "/standings" in url:
                return standings
            if url.endswith("/injuries"):
                return injuries
            if "/schedule" in url:
                tid = int(url.split("/teams/")[1].split("/")[0])
                return sched(tid, 3 - tid)
            if "KXNBASPREAD" in url:
                return kal_sp
            if "KXNBAGAME" in url:
                return kal_ml
            return None

        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "docs")); os.makedirs(os.path.join(tmp, "data"))
        old = (u.j, u.ROOT, u.CACHE_PATH)
        u.j, u.ROOT, u.CACHE_PATH = fake, tmp, os.path.join(tmp, "data", "cache.json")
        try:
            u.main()
            out = json.load(open(os.path.join(tmp, "docs", "data.json")))
        finally:
            u.j, u.ROOT, u.CACHE_PATH = old
        self.assertEqual(len(out["games"]), 1)
        g = out["games"][0]
        self.assertIsNotNone(g["model"])
        self.assertEqual(g["books"], {"DraftKings": -3.5})
        self.assertIn("Kalshi", g["markets"])
        self.assertAlmostEqual(g["probs"]["Kalshi"], 0.60 / 1.02, places=2)
        self.assertAlmostEqual(g["probs"]["DraftKings"], (160 / 260) / ((160 / 260) + (100 / 235)), places=2)
        self.assertTrue(os.path.exists(os.path.join(tmp, "data", "cache.json")))
        self.assertTrue(any("Star" in i for i in g["injuries"]["home"]))


class FullLeague(unittest.TestCase):
    """Run main() with a simulated 30-team league so the fitted model is exercised."""
    def test_fitted_model_end_to_end(self):
        import test_ratings as tr
        ids, true, sched, now = tr.simulate(seed=5, days=60)
        shift = (datetime.now(timezone.utc) - now).days + 1  # move the fake season to just before today
        from datetime import timedelta as td

        def moved(lst):
            out = []
            for g in lst:
                d = (datetime.fromisoformat(g["date"].replace("Z", "+00:00")) + td(days=shift)).strftime("%Y-%m-%dT%H:%MZ")
                out.append(dict(g, date=d))
            return out
        sched = {t: moved(l) for t, l in sched.items()}
        code = {t: tr.CODES[i] for i, t in enumerate(ids)}
        entries = [{"team": {"id": t, "abbreviation": code[t]},
                    "stats": [{"name": "wins", "value": 10}, {"name": "losses", "value": 10},
                              {"name": "differential", "value": 0.0}]} for t in ids]
        h, a = ids[0], ids[1]
        start = (datetime.now(timezone.utc) + timedelta(hours=5)).strftime("%Y-%m-%dT%H:%MZ")
        ev = {"id": "901", "date": start, "shortName": "X @ Y",
              "status": {"type": {"state": "pre", "completed": False}},
              "competitions": [{"odds": [], "competitors": [
                  {"homeAway": "home", "team": team(h, code[h], "H"), "records": [], "leaders": []},
                  {"homeAway": "away", "team": team(a, code[a], "A"), "records": [], "leaders": []}]}]}
        day = datetime.now(u.ET).strftime("%Y%m%d")
        names = ["gamesPlayed", "avgMinutes", "avgPoints", "avgFieldGoalsMade", "avgFieldGoalsAttempted",
                 "avgFreeThrowsMade", "avgFreeThrowsAttempted", "avgRebounds", "avgAssists", "avgSteals",
                 "avgBlocks", "avgFouls", "avgTurnovers"]
        star = {"athlete": {"id": "55", "displayName": "Big Star", "teamId": h},
                "categories": [{"values": [20, 35, 28, 10, 19, 6, 7, 7, 7, 1.3, .8, 2.2, 3]}]}

        def fake(url):
            if "/scoreboard" in url:
                return {"leagues": [{"season": {"year": 2027}}], "events": [ev] if day in url else []}
            if "/standings" in url:
                return {"children": [{"standings": {"entries": entries}}]}
            if url.endswith("/injuries"):
                return {"injuries": [{"id": h, "injuries": [{"status": "Out", "shortComment": "",
                        "date": datetime.now(timezone.utc).isoformat(),
                        "athlete": {"displayName": "Big Star", "links": [{"href": "https://espn.com/nba/player/_/id/55/x"}]}}]}]}
            if "byathlete" in url:
                return {"categories": [{"name": "all", "names": names}], "athletes": [star]}
            if "/summary?event=" in url:
                return {"predictor": {"homeTeam": {"gameProjection": "61.5"}},
                        "againstTheSpread": [{"team": {"abbreviation": code[h]}, "records": [{"type": "ats", "summary": "8-6-0"}]}],
                        "seasonseries": [{"summary": "Tied 1-1"}]}
            if "/schedule" in url:
                tid = url.split("/teams/")[1].split("/")[0]
                season = int(url.split("season=")[1])
                if season != 2027:
                    return {"events": []}
                evs = []
                for g in sched[tid]:
                    me_home = g["home"]
                    evs.append({"date": g["date"], "competitions": [{"status": {"type": {"completed": True}},
                        "competitors": [
                            {"team": {"id": tid}, "homeAway": "home" if me_home else "away", "score": {"value": g["pts"]}},
                            {"team": {"id": g["opp"]}, "homeAway": "away" if me_home else "home", "score": {"value": g["opp_pts"]}}]}]})
                return {"events": evs}
            return None

        tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(tmp, "docs")); os.makedirs(os.path.join(tmp, "data"))
        old = (u.j, u.ROOT, u.CACHE_PATH)
        u.j, u.ROOT, u.CACHE_PATH = fake, tmp, os.path.join(tmp, "data", "cache.json")
        u._cache.clear()
        try:
            u.main()
            with open(os.path.join(tmp, "docs", "data.json")) as f:
                out = json.load(f)
        finally:
            u.j, u.ROOT, u.CACHE_PATH = old
            u._cache.clear()
        g = out["games"][0]
        self.assertIn("strength", g["model"])
        self.assertIsNotNone(g["model"]["total"])
        self.assertEqual(g["probs"]["ESPN BPI"], 0.615)
        self.assertEqual(g["context"]["series"], "Tied 1-1")
        self.assertEqual(g["context"]["key_out"]["home"][0]["name"], "Big Star")
        self.assertLess(g["model"]["parts"]["injuries"], -2.0)   # home star is out
        self.assertEqual(len(out["league"]["teams"]), 30)
        self.assertIn("back_to_back", out["league"]["effects"])
        self.assertTrue(out["league"]["games_used"] > 200)


if __name__ == "__main__":
    unittest.main()


class PaperTradeTests(unittest.TestCase):
    def test_paper_trade_spreads_and_totals(self):
        import update as u
        rows = [
            # model likes home by 4 more than market; home covers
            {"model": -9.0, "market": -5.0, "margin": 10.0, "tot": 220.0, "mtot": 214.0, "atot": 222.0},
            # model likes away by 4 more; home covers -> loss
            {"model": -1.0, "market": -5.0, "margin": 10.0, "tot": 210.0, "mtot": 214.0, "atot": 200.0},
            # small gap, skipped at 3.0
            {"model": -5.5, "market": -5.0, "margin": 3.0, "tot": 214.5, "mtot": 214.0, "atot": 215.0},
        ]
        out = u.paper_trade(rows, rows)
        self.assertEqual(out["spread_3"]["bets"], 2)
        self.assertEqual(out["spread_3"]["wins"], 1)
        self.assertAlmostEqual(out["spread_3"]["roi"], round((100 / 110 - 1) / 2, 3))
        self.assertEqual(out["total_3"]["bets"], 2)   # over wins (222>214), under wins (200<214)
        self.assertEqual(out["total_3"]["wins"], 2)
