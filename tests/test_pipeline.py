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


if __name__ == "__main__":
    unittest.main()
