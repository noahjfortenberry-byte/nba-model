import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import update as u


class Tests(unittest.TestCase):
    def test_home_favorite_curve(self):
        # Cavs home, strikes from the live market: P(Cavs cover -N)
        pts = [u.cover_point(True, -5.5, .39), u.cover_point(True, -3.5, .455),
               u.cover_point(True, -2.5, .485), u.cover_point(True, -1.5, .53)]
        s = u.implied_spread(pts)
        self.assertTrue(-2.5 <= s <= -1.5, s)

    def test_away_favorite(self):
        # Away team favored by ~4: P(home margin > x) crosses .5 near x = -4
        pts = [u.cover_point(False, -3.5, .52), u.cover_point(False, -4.5, .47)]
        s = u.implied_spread(pts)
        self.assertAlmostEqual(s, 4.0, delta=0.6)

    def test_no_crossing(self):
        self.assertIsNone(u.implied_spread([(1.5, .9), (2.5, .8)]))
        self.assertIsNone(u.implied_spread([(1.5, .4)]))

    def test_isotonic(self):
        s = u.implied_spread([(1.5, .45), (2.5, .55), (3.5, .30), (0.5, .6)])
        self.assertIsNotNone(s)

    def test_rest(self):
        self.assertEqual(u.rest_effect(1), u.BACK_TO_BACK)
        self.assertEqual(u.rest_effect(2), 0.0)
        self.assertEqual(u.rest_effect(None), 0.0)

    def test_phi(self):
        self.assertAlmostEqual(u.phi(0), 0.5)
        self.assertGreater(u.phi(5), 0.6)

    def test_american(self):
        self.assertAlmostEqual(u.american_to_prob("-141"), 0.5851, places=3)
        self.assertAlmostEqual(u.american_to_prob("+119"), 0.4566, places=3)

    def test_code_alias(self):
        self.assertEqual(u.code("NY"), "NYK")
        self.assertEqual(u.code("utah"), "UTA")

    def test_injury_penalty(self):
        leaders = {"pointsPerGame": {"id": "1", "name": "Star", "val": 25.0}}
        items = [{"name": "Star", "id": "1", "level": "Out", "detail": ""},
                 {"name": "Bench", "id": "9", "level": "Questionable", "detail": ""}]
        pen, shown = u.injury_penalty(items, leaders)
        self.assertAlmostEqual(pen, 3.5 + 0.5 * 0.35)
        self.assertEqual(shown[0]["name"], "Star")

    def test_long_term_injury_discount(self):
        leaders = {"pointsPerGame": {"id": "1", "name": "Star", "val": 25.0}}
        fresh = [{"name": "Star", "id": "1", "level": "Out", "detail": "", "age_days": 2}]
        old = [{"name": "Star", "id": "1", "level": "Out", "detail": "", "age_days": 60}]
        self.assertAlmostEqual(u.injury_penalty(old, leaders)[0], u.injury_penalty(fresh, leaders)[0] * 0.5)

    def test_kalshi_ml(self):
        import datetime as dt
        kml = {("IND", "CLE"): {dt.date(2026, 12, 1): {"CLE": 0.60, "IND": 0.45}}}
        g = {"away": {"code": "IND"}, "home": {"code": "CLE"}, "start": "2026-12-02T00:00Z"}
        self.assertAlmostEqual(u.kalshi_ml_for_game(g, kml), 0.60 / 1.05, places=3)
        kml2 = {("IND", "CLE"): {dt.date(2026, 12, 1): {"CLE": 0.60}}}
        self.assertIsNone(u.kalshi_ml_for_game(g, kml2))

    def test_kalshi_price(self):
        self.assertAlmostEqual(u.kalshi_price({"yes_bid_dollars": "0.40", "yes_ask_dollars": "0.46"}), 0.43)
        self.assertEqual(u.kalshi_price({"yes_bid_dollars": "0.10", "yes_ask_dollars": "0.60", "last_price_dollars": "0.30"}), 0.30)
        self.assertIsNone(u.kalshi_price({"yes_bid_dollars": "0", "yes_ask_dollars": "0", "last_price_dollars": "0"}))

    def test_kalshi_ticker_and_game(self):
        kal = {("TOR", "HOU"): {__import__("datetime").date(2026, 12, 1): [
            ("TOR", 8.5, .13), ("TOR", 6.5, .17), ("HOU", 2.5, .30), ("HOU", 0.5, .62)]}}
        g = {"away": {"code": "TOR"}, "home": {"code": "HOU"}, "start": "2026-12-02T01:00Z"}
        s = u.kalshi_for_game(g, kal)
        self.assertIsNotNone(s)


if __name__ == "__main__":
    unittest.main()
