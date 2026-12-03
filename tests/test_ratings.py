import os, random, sys, unittest
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import players as pl
import ratings as rt
import update as u

CODES = list(rt.COORDS)


def simulate(seed=1, days=120, b2b=-2.5):
    """A fake league with known team strengths, home court 2.5 and a back-to-back penalty."""
    rnd = random.Random(seed)
    ids = [str(i + 1) for i in range(30)]
    true = {t: rnd.gauss(0, 4) for t in ids}
    start = datetime(2026, 10, 25, 23, 0, tzinfo=timezone.utc)
    last_day = {}
    sched = {t: [] for t in ids}
    for d in range(days):
        day = start + timedelta(days=d)
        avail = [t for t in ids if rnd.random() < 0.5]
        rnd.shuffle(avail)
        for k in range(0, len(avail) - 1, 2):
            h, a = avail[k], avail[k + 1]
            adj = 0.0
            if last_day.get(h) == d - 1:
                adj += b2b
            if last_day.get(a) == d - 1:
                adj -= b2b
            m = true[h] - true[a] + 2.5 + adj + rnd.gauss(0, 11)
            hp = 110 + m / 2
            ap = 110 - m / 2
            iso = day.strftime("%Y-%m-%dT%H:%MZ")
            sched[h].append({"date": iso, "opp": a, "home": True, "pts": hp, "opp_pts": ap})
            sched[a].append({"date": iso, "opp": h, "home": False, "pts": ap, "opp_pts": hp})
            last_day[h] = last_day[a] = d
    return ids, true, sched, start + timedelta(days=days)


def corr(x, y):
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = sum((a - mx) ** 2 for a in x) ** .5
    sy = sum((b - my) ** 2 for b in y) ** .5
    return sxy / (sx * sy)


class RatingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ids, cls.true, sched, cls.now = simulate()
        cls.schedules = {(t, 2027): lst for t, lst in sched.items()}
        cls.games = rt.unique_games(cls.schedules)
        cls.fit = rt.fit_strength(cls.games, 2027, cls.now, halflife=1e6)

    def test_unique_games_counts_each_game_once(self):
        total = sum(len(l) for l in self.schedules.values())
        self.assertEqual(len(self.games) * 2, total)

    def test_recovers_team_strength(self):
        est = [self.fit["teams"][t]["net"] for t in self.ids]
        tru = [self.true[t] for t in self.ids]
        self.assertGreater(corr(est, tru), 0.9)

    def test_recovers_home_court(self):
        self.assertAlmostEqual(self.fit["hca"], 2.5, delta=0.8)

    def test_net_is_offense_minus_defense(self):
        t = self.fit["teams"][self.ids[0]]
        self.assertAlmostEqual(t["net"], t["off"] - t["def"], places=6)

    def test_carry_over_prior_from_last_season(self):
        # Last season a team was dominant; with no games yet this season it
        # should still start rated well above average (70% carried over).
        prev = [dict(g, season=2026) for g in self.games]
        fit = rt.fit_strength(prev, 2027, self.now, carry=0.7)
        best = max(self.ids, key=lambda t: self.true[t])
        self.assertGreater(fit["teams"][best]["net"], 0)
        none = rt.fit_strength(prev, 2027, self.now, carry=0.0)
        self.assertLess(abs(none["teams"][best]["net"]), 1e-9)

    def test_recent_games_weigh_more(self):
        # A team that collapses late should rate lower with a short half-life
        games = [dict(g) for g in self.games]
        victim = self.ids[0]
        for g in games:
            if g["home"] == victim and g["date"] > "2026-12-10":
                g["hp"] -= 15
            if g["away"] == victim and g["date"] > "2026-12-10":
                g["ap"] -= 15
        flat = rt.fit_strength(games, 2027, self.now, halflife=1e6, k0=1.0)["teams"][victim]["net"]
        recent = rt.fit_strength(games, 2027, self.now, halflife=20, k0=1.0)["teams"][victim]["net"]
        self.assertLess(recent, flat - 2)

    def test_learns_back_to_back_penalty(self):
        code_of = {t: CODES[i] for i, t in enumerate(self.ids)}
        loc = {t: rt.COORDS[c] for t, c in code_of.items()}
        lists = rt.build_team_lists(self.schedules)
        beta, sd, rows = rt.fit_effects(self.games, self.fit, lists, loc, code_of)
        self.assertLess(beta[0], -1.0)      # back-to-back hurts
        self.assertGreater(beta[0], -4.0)   # but not absurdly
        self.assertGreater(rows, 500)
        self.assertTrue(8 < sd < 16)

    def test_ridge_returns_prior_without_data(self):
        self.assertEqual([round(x, 6) for x in rt.ridge([], [], rt.PRIORS, 100.0)], rt.PRIORS)

    def test_features_and_descriptions(self):
        lst = [{"date": "2026-11-01T23:00Z", "opp": "9", "home": True},
               {"date": "2026-11-02T23:00Z", "opp": "5", "home": False}]
        loc = {"1": rt.COORDS["BOS"], "5": rt.COORDS["LAL"], "9": rt.COORDS["BOS"]}
        f = rt.team_features(lst, 1, "1", loc)
        self.assertEqual(f["back_to_back"], 1.0)
        self.assertGreater(f["miles"], 2000)
        notes = rt.describe_spots(f, False, "DEN")
        self.assertTrue(any("Back-to-back" in n for n in notes))
        self.assertTrue(any("miles" in n for n in notes))
        self.assertTrue(any("altitude" in n for n in notes))

    def test_haversine(self):
        d = rt.haversine(rt.COORDS["BOS"], rt.COORDS["LAL"])
        self.assertAlmostEqual(d, 2600, delta=100)


def athlete(aid, name, tid, **kw):
    base = dict(gamesPlayed=20, avgMinutes=34.0, avgPoints=25.0, avgFieldGoalsMade=9.0, avgFieldGoalsAttempted=18.0,
                avgFreeThrowsMade=5.0, avgFreeThrowsAttempted=6.0, avgRebounds=6.0, avgAssists=6.0, avgSteals=1.2,
                avgBlocks=0.6, avgFouls=2.2, avgTurnovers=3.0)
    base.update(kw)
    names = list(base)
    return {"athlete": {"id": aid, "displayName": name, "teamId": tid},
            "categories": [{"values": [base[n] for n in names]}]}, names


class PlayerTests(unittest.TestCase):
    def data(self):
        star, names = athlete("1", "Star", "2")
        bench, _ = athlete("2", "Bench", "2", avgMinutes=10.0, avgPoints=3.0, avgFieldGoalsMade=1.2,
                           avgFieldGoalsAttempted=3.0, avgFreeThrowsMade=.5, avgFreeThrowsAttempted=.8,
                           avgRebounds=1.5, avgAssists=.8, avgSteals=.3, avgBlocks=.1, avgFouls=1.5, avgTurnovers=.8)
        new, _ = athlete("3", "Rookie", "2", gamesPlayed=2)
        return {"categories": [{"name": "all", "names": names}], "athletes": [star, bench, new]}

    def test_parse_and_value(self):
        vals = pl.build_values(pl.parse_byathlete(self.data()))
        self.assertIn("1", vals)
        self.assertNotIn("3", vals)  # too few games
        self.assertGreater(vals["1"]["value"], 3.0)
        self.assertLessEqual(vals["1"]["value"], pl.CONSTANTS["cap_per_player"])
        self.assertLess(vals.get("2", {"value": 0})["value"], 1.0)

    def test_empty(self):
        self.assertEqual(pl.parse_byathlete(None), {})
        self.assertEqual(pl.build_values({}), {})

    def test_injury_impact_uses_player_value(self):
        vals = pl.build_values(pl.parse_byathlete(self.data()))
        items = [{"name": "Star", "id": "1", "level": "Out", "detail": "", "age_days": 2}]
        tot, shown, key = u.injury_impact(items, vals, {})
        self.assertAlmostEqual(tot, vals["1"]["value"], places=2)
        self.assertEqual(key[0]["name"], "Star")
        q = [dict(items[0], level="Questionable")]
        tot2, _, _ = u.injury_impact(q, vals, {})
        self.assertAlmostEqual(tot2, vals["1"]["value"] * 0.35, places=2)

    def test_injury_impact_falls_back_for_unknown_players(self):
        items = [{"name": "Nobody", "id": "99", "level": "Out", "detail": "", "age_days": 1}]
        tot, shown, key = u.injury_impact(items, {}, {})
        self.assertGreater(tot, 0)
        self.assertEqual(key, [])


class BlendTests(unittest.TestCase):
    def test_blend_needs_enough_games(self):
        g = [{"model": -3, "market": -5, "margin": 6}] * 10
        self.assertIsNone(u.tune_blend(g))

    def test_blend_prefers_the_better_source(self):
        rnd = random.Random(3)
        g = []
        for _ in range(60):
            truth = rnd.gauss(0, 6)
            g.append({"model": truth + rnd.gauss(0, 8), "market": truth + rnd.gauss(0, 1), "margin": -truth})
        self.assertGreaterEqual(u.tune_blend(g), 0.8)

    def test_add_blend(self):
        games = [{"model": {"spread": -4.0}, "books": {"DK": -6.0}, "markets": {}}]
        u.add_blend(games, {})
        self.assertAlmostEqual(games[0]["best"]["spread"], -4.6, places=1)
        u.add_blend(games, {"blend_weight": 1.0})
        self.assertEqual(games[0]["best"]["spread"], -6.0)


class InjuryScaleTests(unittest.TestCase):
    def rows(self, true_scale, n=200, seed=2):
        rnd = random.Random(seed)
        out = []
        for _ in range(n):
            base, inj = rnd.gauss(0, 5), rnd.gauss(0, 3)
            out.append({"base": base, "inj": inj, "margin": base + true_scale * inj + rnd.gauss(0, 12)})
        return out

    def test_needs_enough_games(self):
        self.assertIsNone(u.fit_injury_scale(self.rows(1.0, n=10)))

    def test_moves_toward_truth_but_is_bounded(self):
        low = u.fit_injury_scale(self.rows(0.2))
        high = u.fit_injury_scale(self.rows(2.5))
        self.assertLess(low, 0.9)
        self.assertGreater(high, 1.1)
        self.assertGreaterEqual(low, 0.5)
        self.assertLessEqual(high, 1.5)


class AlertTests(unittest.TestCase):
    def game(self, gap_spread=-8.0, out=True):
        return {"id": "1", "state": "pre", "away": {"abbr": "AAA", "name": "Ants"}, "home": {"abbr": "BBB", "name": "Bees"},
                "model": {"spread": gap_spread}, "books": {"DraftKings": -2.0}, "markets": {},
                "context": {"key_out": {"home": [{"name": "Star", "level": "Out", "points": 4.0}] if out else [], "away": []}}}

    def test_first_run_is_silent_then_fires_once(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "alerts.json")
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.assertEqual(u.update_alerts([self.game()], path, now, notify=False), [])
        self.assertEqual(u.update_alerts([self.game()], path, now, notify=False), [])  # already seen
        g2 = self.game()
        g2["id"] = "2"
        got = u.update_alerts([self.game(), g2], path, now, notify=False)
        kinds = sorted(a["kind"] for a in got)
        self.assertEqual(kinds, ["gap", "injury"])
        again = u.update_alerts([self.game(), g2], path, now, notify=False)
        self.assertEqual(len(again), 2)  # still shown in the 24h window, not duplicated
        self.assertEqual(len(u.update_alerts([self.game(), g2], path, now, notify=False)), 2)

    def test_small_gap_and_minor_players_do_not_fire(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "alerts.json")
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        u.update_alerts([], path, now, notify=False)
        quiet = self.game(gap_spread=-3.0, out=False)
        self.assertEqual(u.update_alerts([quiet], path, now, notify=False), [])


class RecordTests(unittest.TestCase):
    def preds(self):
        rnd = random.Random(7)
        out = {}
        for i in range(60):
            truth = rnd.gauss(0, 6)
            margin = truth + rnd.gauss(0, 11)
            market = -truth + rnd.gauss(0, 1.0)
            model = -truth + rnd.gauss(0, 5)
            out[str(i)] = {"start": "2026-12-01", "model": model, "market": market, "m0": market + rnd.gauss(0, 1),
                           "p": u.phi(-model / 12), "mp": u.phi(-market / 12), "margin": margin,
                           "tot": 225 + 3, "mtot": 224, "atot": 224 + rnd.gauss(0, 15),
                           "live": {"2": {"m": 0.6, "e": 0.55}}}
        return out

    def test_summary_has_all_measures(self):
        r = u.summarize_record(self.preds())
        for k in ("brier_model", "brier_market", "calibration", "line_move", "disagree", "totals", "live"):
            self.assertIn(k, r)
        self.assertEqual(r["games"], 60)
        self.assertTrue(0 < r["brier_model"] < 0.4)
        self.assertEqual(r["live"]["2"]["games"], 60)
        self.assertIn("model_bias", r["totals"])

    def test_totals_adjustment_is_shrunk(self):
        small = {str(i): {"tot": 230, "atot": 220} for i in range(10)}
        big = {str(i): {"tot": 230, "atot": 220} for i in range(300)}
        self.assertEqual(u.total_adjustment({}), 0.0)
        self.assertLess(u.total_adjustment(small), 3.0)
        self.assertGreater(u.total_adjustment(big), 8.0)

    def test_live_probability(self):
        # Home up 15 with one minute left is nearly certain; tied late leans on the pregame margin
        self.assertGreater(u.live_prob(0, 15, 4, "1:00"), 0.99)
        self.assertGreater(u.live_prob(8, 0, 4, "2:00"), 0.53)
        self.assertAlmostEqual(u.live_prob(0, 0, 1, "12:00"), 0.5, places=2)
        self.assertEqual(u.clock_seconds("7:30"), 450)
        self.assertEqual(u.clock_seconds("45.3"), 45.3)


class HistoryTests(unittest.TestCase):
    def test_collects_resumes_and_finishes(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "history.json")
        calls = []
        orig = u.fetch_schedule
        u.fetch_schedule = lambda t, sn: (calls.append((t, sn)) or [{"date": "x", "opp": "9", "home": True, "pts": 100.0, "opp_pts": 99.0}])
        try:
            h1 = u.collect_history(["1", "2"], 2027, path, budget=-1)  # no time: downloads nothing
            self.assertFalse(h1["done"])
            self.assertEqual(calls, [])
            h2 = u.collect_history(["1", "2"], 2027, path, budget=60)
            self.assertTrue(h2["done"])
            self.assertEqual(sorted(h2["seasons"]), ["2022", "2023", "2024", "2025"])
            n = len(calls)
            u.collect_history(["1", "2"], 2027, path, budget=60)
            self.assertEqual(len(calls), n)  # finished history is never refetched
        finally:
            u.fetch_schedule = orig


if __name__ == "__main__":
    unittest.main()
