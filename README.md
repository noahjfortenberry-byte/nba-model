# NBA game models

A static website that refreshes itself every few minutes. For each upcoming NBA game it shows:

- the model's projected spread and win probability
- sportsbook lines (DraftKings from ESPN, plus more books if you add an Odds API key)
- prediction market lines from Kalshi
- recent head-to-head results, injuries, and each team's advantages and disadvantages
- a running track record of how the model's projections did against actual results

## How it works

1. `.github/workflows/update.yml` runs on GitHub's servers every 5 minutes from 8 AM to 1 AM Central and saves its results to a separate `data` branch.
2. It runs `scripts/update.py`, which pulls the data, runs the model, and writes `docs/data.json`.
3. The workflow saves the new data to a separate `data` branch (so the website is not rebuilt each time).
4. GitHub Pages serves `docs/index.html`. The page reads the data branch every minute, and also asks ESPN directly every 30 seconds for the latest DraftKings lines and win chances.

You can also run it by hand: Actions tab, "Update NBA data", "Run workflow".

## Adding more sportsbooks (optional)

1. Get a free key at https://the-odds-api.com.
2. In the repository, go to Settings, Secrets and variables, Actions, New repository secret.
3. Name it `ODDS_API_KEY` and paste the key.

The next run picks it up. Each run uses one request, well inside the free monthly allowance.

## The model

Projected home margin = (home strength - away strength) + home court + rest + injuries.

- Strength: season average scoring margin (pulled toward zero early in the season), blended with the last 10 games.
- Home court: +2.3 points.
- Rest: -2.0 points for the second game in two nights, +0.5 for two or more days off.
- Injuries: each injured player costs points based on status (out, doubtful, questionable) and whether he leads his team in scoring, rebounds, or assists. This is the roughest part.
- Win probability: a normal curve with a 12-point standard deviation.

The Kalshi spread is the point where the market's chance of covering crosses 50%.

Edit the constants at the top of `scripts/update.py` to change the model.

## If something breaks

GitHub emails the repository owner when a run fails. The site keeps showing the last good data. Most failures are one of the data sources changing its format.

## Files

- `scripts/update.py` fetches the data and runs the model
- `docs/index.html` is the website
- `docs/data.json` is the latest output (written by the script)
- `data/predictions.json` is the saved projections used for the track record
- `tests/` checks the math
