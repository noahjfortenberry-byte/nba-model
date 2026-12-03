# NBA game models

A static website that refreshes itself every few minutes. For each upcoming NBA game it shows:

- the model's projected spread and win probability
- sportsbook lines (DraftKings from ESPN, plus more books if you add an Odds API key)
- prediction market lines from Kalshi
- recent head-to-head results, injuries, and each team's advantages and disadvantages
- a running track record of how the model's projections did against actual results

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

- Strength (`scripts/ratings.py`): offense and defense ratings for all 30 teams, fitted from every game this season (last season counts lightly), adjusted for opponent strength, with recent games weighted more.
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
- Ratings were tuned by replaying four seasons of games (about 4,000 games). Margin error settled near 14.27 points; margin caps, short-term form, and blends of short and long windows made no measurable difference.
- Totals use their own faster-moving ratings (half-life 20 days), which cut total error from 18.88 to about 18.78 points in the replay.
- Every graded game keeps the last lines seen before tip-off (per book and Kalshi), so the track record includes a paper-trading summary at -110 prices. Predictions are kept for 800 days.
- Injury impact is still judgment-based and cannot be tested on past games (no historical injury data); it self-calibrates as games are graded.
