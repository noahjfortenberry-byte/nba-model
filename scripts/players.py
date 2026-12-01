"""Player-level value, used to size injuries.

Each player's per-minute box-score production (a Game Score style formula) is
compared with a replacement-level player. Multiplying the gap by the minutes
the player normally plays gives an estimate of the margin points the team
loses when he sits. The conversion constants are judgment calls, not fitted,
and are listed in CONSTANTS so they are easy to adjust.
"""

CONSTANTS = {
    "replacement_gs_per_min": 0.30,  # production of a typical replacement player
    "points_per_gs": 0.50,           # margin points per game-score point above replacement
    "min_games": 5,
    "min_minutes": 8.0,
    "cap_per_player": 8.0,
}


def parse_byathlete(data):
    """ESPN byathlete JSON -> {athlete_id: {name, team_id, gp, mpg, ...}}."""
    cat_names = []
    for c in (data or {}).get("categories", []):
        cat_names.append((c.get("name"), c.get("names") or []))
    out = {}
    for row in (data or {}).get("athletes", []):
        ath = row.get("athlete") or {}
        stats = {}
        for (cname, names), cat in zip(cat_names, row.get("categories", [])):
            vals = cat.get("values") or []
            for n, v in zip(names, vals):
                stats.setdefault(n, v)
        aid = str(ath.get("id", ""))
        if not aid:
            continue
        out[aid] = {"name": ath.get("displayName"), "team_id": str(ath.get("teamId", "")),
                    "stats": stats}
    return out


def _f(stats, key):
    v = stats.get(key)
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def player_value(p):
    """Return dict(mpg, gp, ppg, gs_min, value) or None if too little data."""
    s = p["stats"]
    gp, mpg = _f(s, "gamesPlayed"), _f(s, "avgMinutes")
    if gp < CONSTANTS["min_games"] or mpg < CONSTANTS["min_minutes"]:
        return None
    gs = (_f(s, "avgPoints") + 0.4 * _f(s, "avgFieldGoalsMade") - 0.7 * _f(s, "avgFieldGoalsAttempted")
          - 0.4 * (_f(s, "avgFreeThrowsAttempted") - _f(s, "avgFreeThrowsMade"))
          + 0.5 * _f(s, "avgRebounds") + _f(s, "avgAssists") + _f(s, "avgSteals")
          + 0.7 * _f(s, "avgBlocks") - 0.4 * _f(s, "avgFouls") - _f(s, "avgTurnovers"))
    gs_min = gs / mpg
    gap = max(0.0, gs_min - CONSTANTS["replacement_gs_per_min"])
    # fewer games played means a noisier read, so pull the value down a little
    shrink = gp / (gp + 4.0)
    value = min(gap * mpg * CONSTANTS["points_per_gs"] * shrink, CONSTANTS["cap_per_player"])
    return {"mpg": round(mpg, 1), "gp": int(gp), "ppg": round(_f(s, "avgPoints"), 1),
            "gs_min": round(gs_min, 3), "value": round(value, 2)}


def build_values(parsed):
    out = {}
    for aid, p in parsed.items():
        v = player_value(p)
        if v:
            v.update({"name": p["name"], "team_id": p["team_id"]})
            out[aid] = v
    return out
