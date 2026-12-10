# NBA Odds Lab

[![Tests](https://github.com/noahjfortenberry-byte/nba-model/actions/workflows/tests.yml/badge.svg)](https://github.com/noahjfortenberry-byte/nba-model/actions/workflows/tests.yml) ![License: MIT](https://img.shields.io/badge/license-MIT-blue) ![Python](https://img.shields.io/badge/python-3.12-blue) ![No server](https://img.shields.io/badge/hosting-static%20%2B%20GitHub%20Actions-lightgrey)

![NBA Odds Lab: live game with model, sportsbook and Kalshi prices](docs/img/home.png)

**Live site:** https://noahjfortenberry-byte.github.io/nba-model/ &nbsp;|&nbsp; **Learn the math:** https://noahjfortenberry-byte.github.io/nba-model/learn.html &nbsp;|&nbsp; **Method & findings:** https://noahjfortenberry-byte.github.io/nba-model/methodology.html

An open sports data and statistics education project aimed at a younger audience that sees heavy sports-betting and prediction-market promotion. It teaches the math behind betting (implied probability, the sportsbook's cut, expected value, parlays, luck vs. skill, variance) with interactive calculators and live NBA data. **Question:** can a transparent model built only from public data (scores, schedules, injury reports) match or beat the closing lines from sportsbooks and Kalshi, and where do the two disagree? Every projection is saved before the game, graded afterward, and published, so the answer is measured rather than claimed.

Educational content only.

## What it does

- Learn-the-math page: five interactive tools (odds and vig, break-even and expected value, parlays, luck vs. skill, variance simulator), a sportsbook-vs-prediction-market explainer, and common myths. Pure client-side JavaScript with its own tests (`tests/test_odds.js`); nothing is tracked.
- Automated data pipeline: GitHub Actions pulls ESPN, The Odds API and Kalshi data about once a minute, refits the model, and publishes static JSON (no servers, no hosting cost).
- Statistical model: opponent-adjusted offense/defense ratings with a carry-over prior, fitted home court, ridge-regression schedule effects, player-level injury sizing, and a separate totals model.
- Walk-forward backtest on about 4,000 games across four seasons: every game is predicted using only earlier games.
- Public, self-grading track record: model vs. market margin error, calibration, Brier scores, line movement, and a hypothetical market-efficiency test using saved closing lines.
- Live game view: play-by-play and a live win-probability model compared with ESPN's.
- 41 automated tests; all data downloadable as JSON.

## Results so far

| Walk-forward backtest, 4,004 games (2024-2027) | Margin error (pts) | Winners right | Brier |
|---|---|---|---|
| Home court only (baseline) | 15.96 | 54.5% | 0.249 |
| Team ratings, no carry-over | 14.43 | 65.7% | 0.213 |
| Team ratings, current model | 14.33 | 66.6% | 0.211 |

Reproduce with `python scripts/backtest.py --fetch` (about 10 seconds).

Live results against the market are tracked on the site. In a small early sample (39 games) the model was roughly tied with the market and not yet profitable in the hypothetical test; that is the expected outcome for a model without lineup information, and it is reported as-is. Ideas that did not help (blowout caps, extra recency weighting, blended windows) are documented in the methodology page.

**Limitations:** no historical injury or line data to validate those parts, small live sample, scores-and-schedule features only.

## How it works

1. `.github/workflows/update.yml` runs on GitHub's servers every 5 minutes, around the clock. Each run refreshes the data about once a minute and saves the results to a separate `data` branch.
2. It runs `scripts/update.py`, which pulls the data, runs the model, and writes `docs/data.json`.
3. The workflow saves the new data to a separate `data` branch (so the website is not rebuilt each time).
4. GitHub Pages serves `docs/index.html`. The page reads the data branch every minute, and also asks ESPN directly every 30 seconds for the latest DraftKings lines and win chances.

You can also run it by hand: Actions tab, "Update NBA data", "Run workflow".

## Adding more sportsbooks (optional)

1. Get a free key at https://the-odds-api.com.
2. In the repository, go to Settings, Secrets and variables, Actions, New repository secret.
3. Name it `ODDS_API_KEY` and paste the key.

The next run picks it up. Each run uses one request, well inside the free monthly allowance.

## Alerts (optional phone notifications)

The page always shows a 24-hour alert list (new big model-versus-market gaps, and key players ruled out). For phone alerts, install the free ntfy app, subscribe to a long random topic name, and save that name as a repository secret called `NTFY_TOPIC`.

## Checking the model

`python scripts/backtest.py data/cache.json` replays past games, fitting only on earlier results, and reports how well the ratings predict margins for different settings.

## The model

Projected home margin = team strength difference + home court + schedule spots + injuries.

- Strength (`scripts/ratings.py`): offense and defense ratings for all 30 teams, fitted from every game this season (each team starts at 70% of its prior-season rating), adjusted for opponent strength, with recent games weighted more.
- Home court: fitted from the same games.
- Schedule spots: back-to-backs, rest, dense stretches, travel miles and altitude. Each effect is learned from past games with a ridge regression pulled toward sensible priors.
- Injuries (`scripts/players.py`): each player's per-minute production versus a replacement player, times his minutes, scaled by injury status. The conversion constants are estimates, not validated.
- Projected total: from the offense and defense ratings.
- Best estimate: model blended with the market average; the weight is refit from the track record after 30 graded games (30% until then).
- ESPN's own predictor (BPI) is shown as an extra win chance.
- Win probability: a normal curve whose spread comes from the fitted residuals (clamped to 11-14 points).

The Kalshi spread is the point where the market's chance of covering crosses 50%.

Constants live at the top of `scripts/update.py`, `scripts/ratings.py` and `scripts/players.py`.

## If something breaks

GitHub emails the repository owner when a run fails. The site keeps showing the last good data. Most failures are one of the data sources changing its format.

## Files

- `scripts/update.py` fetches the data and runs the model
- `scripts/backtest.py` tests the model on past games
- `scripts/publish_data.sh` publishes the data files (used by the workflow)
- `scripts/ratings.py` and `scripts/players.py` are the team-strength and player-impact models
- `docs/index.html` is the website
- `docs/data.json` is the latest output (written by the script)
- `data/predictions.json` is the saved projections used for the track record
- `tests/` checks the math

## Tuning notes (Dec 2026)
- Ratings were tuned by replaying four seasons of games (about 4,000 games). Margin error settled near 14.3 points; margin caps, short-term form, and blends of short and long windows made no measurable difference.
- Totals use their own faster-moving ratings (half-life 20 days), which trimmed total-points error from about 18.9 to 18.8 in an exploratory replay (not in the backtest script).
- Every graded game keeps the last lines seen before tip-off (per book and Kalshi), so the track record includes a paper-trading summary at -110 prices. Predictions are kept for 800 days.
- Injury impact is still judgment-based and cannot be tested on past games (no historical injury data); it self-calibrates as games are graded.

## Run it yourself

```bash
git clone https://github.com/noahjfortenberry-byte/nba-model.git
cd nba-model
python -m unittest discover -s tests      # 41 Python tests
node tests/test_odds.js                   # calculator math checks
python scripts/backtest.py --fetch        # reproduce the backtest table (about 10 seconds)
python scripts/update.py                  # one full data refresh (needs network access to ESPN and Kalshi)
```

No dependencies beyond the Python and Node standard libraries. Optional: an `ODDS_API_KEY` repository secret adds more sportsbooks.

## Repository map

| Path | What it is |
|---|---|
| `scripts/update.py` | Data pipeline: fetches lines and results, builds each game's projection, grades finished games, writes the JSON the site reads |
| `scripts/ratings.py` | Team ratings, home court and schedule-effect model |
| `scripts/players.py` | Player-level injury sizing |
| `scripts/backtest.py` | Walk-forward backtest (reproduces the results table) |
| `docs/index.html` | The live site (single static page) |
| `docs/learn.html`, `docs/odds.js` | Interactive betting-math tools and their tested logic |
| `docs/methodology.html` | Case study: architecture, validation, limits |
| `tests/` | Python and JavaScript tests |
| `.github/workflows/` | `update.yml` (the data job) and `tests.yml` (CI) |

## Data and attribution

Game data, injuries and ESPN win probabilities come from ESPN's public endpoints; prediction market prices from Kalshi; additional sportsbook lines from The Odds API. This is an independent educational project, not affiliated with or endorsed by any of them. Check each provider's terms before reusing their data.

## License

MIT, see `LICENSE`.
