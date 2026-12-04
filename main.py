#!/usr/bin/env python3
"""RuleScore -- steady-growth radar for Roblox breakouts.

Reads a snapshot of Roblox games (one JSON file per case) and ranks the
games most likely to reach 100,000 visits within 30 days of the snapshot.

Design
------
1.  Week kind first.  Established games (visits >= 25,000) act as a
    barometer for the whole platform week:
      * drift D2 = sum of their last-day visits / sum of their first-day
        visits.  No-breakout weeks sit near 0.81-0.82, quiet weeks near
        0.93-1.04, so D2 < 0.88 means "nothing breaks out" -> answer [].
      * drift D3 = median over established games of
        (sum of last 3 daily visits) / (sum of first 3 daily visits).
        D3 < 0.97 is a quiet week (few breakouts, pick 3),
        D3 < 1.15 is a normal week (pick 6), otherwise viral (pick 10).
    Both drifts are only trusted when at least 10 established games exist;
    otherwise no gate is applied and up to 10 games are picked.

2.  Per eligible game (visits < 25,000) a breakout score is built from
    three ingredients, all computed on the live days only (the trailing
    run of days with visits > 0; leading zeros carry no information):
      * level L = median of the last 5 live days.  A median, not the last
        day and not the mean, because one-day spikes are the main trap:
        a game can end on a 7,498-day and be dead the next morning.
      * growth G = L / (median of the first 5 live days), clipped to
        [0.2, 3.0].  Steady multi-day growth is rewarded; a one-day
        explosion is not, because the median ignores it.
      * winsorized log-slope: each live day is clipped to 3x the median
        live day, then a log-linear regression slope is fitted.  The
        winsorizing keeps a single spike day from inflating the slope.
        The slope is shrunk by min(1, (live_days - 1) / 5) because a
        slope fitted on 2 points is mostly noise (two-day-old launches
        with one jump look like rockets), then clipped to [-0.15, 0.30]
        and exponentiated with factor 10: exp(10 * slope).
    score = L * exp(10 * slope) * G / (100,000 - visits).

3.  Quality multiplier: favourites share and session length are real
    engagement signals, and favourites share is the stronger of the two
    (the breakouts the dev set misses are consistently the games whose
    players favourite them at a high rate):
        1 + 2.5 * min(1, max(0, fav_share - 0.02) / 0.10)
          + 0.4 * min(1, avg_session_min / 25).

4.  Spike penalty: peak = max daily visits, spike = peak / median of the
    remaining days.  When spike > 4 the score is multiplied by
    0.5 ** log2(spike / 4), so a 32x one-day spike is cut to ~12% of its
    score.  A single strong day is normal launch noise, not proof the
    game already had its one big day, so the penalty only bites on peaks
    clearly above the rest of the series.  Games that already exploded
    have exhausted their runway.

5.  Ranking is by score descending, ties broken by game id ascending, so
    the output is fully deterministic.  Each id appears at most once and
    at most k ids are returned, where k comes from the week kind.

The program is stdlib-only, reads $MAKEFUN_INPUT_DIR (default /input),
writes $MAKEFUN_OUTPUT_DIR (default /output), one <id>.out JSON file per
<input>.in file, and never touches the network.
"""

import json
import math
import os
import sys

BREAKOUT_TARGET = 100000
ELIGIBLE_MAX_VISITS = 25000
ESTABLISHED_MIN_VISITS = 25000
MIN_ESTABLISHED_FOR_GATE = 10
EMPTY_DRIFT_THRESHOLD = 0.88
QUIET_DRIFT_THRESHOLD = 0.97
VIRAL_DRIFT_THRESHOLD = 1.15
SLOPE_FACTOR = 10.0
GROWTH_CLIP = 3.0
SPIKE_THRESHOLD = 4.0
WINDOW = 5


def median(values):
    """Median of a non-empty list of numbers."""
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def log_slope(values):
    """Slope of a log-linear fit of values against their index."""
    points = [(i, math.log(v)) for i, v in enumerate(values) if v > 0]
    if len(points) < 2:
        return 0.0
    n = len(points)
    mean_x = sum(p[0] for p in points) / n
    mean_y = sum(p[1] for p in points) / n
    denom = sum((p[0] - mean_x) ** 2 for p in points)
    if denom == 0:
        return 0.0
    return sum((p[0] - mean_x) * (p[1] - mean_y) for p in points) / denom


def week_kind(games):
    """Return (is_empty_week, pick_count) from the established games."""
    established = [g for g in games if g.get("visits", 0) >= ESTABLISHED_MIN_VISITS]
    if len(established) < MIN_ESTABLISHED_FOR_GATE:
        return False, 10
    first_total = sum(g["daily_visits"][0] for g in established)
    last_total = sum(g["daily_visits"][-1] for g in established)
    drift = last_total / first_total if first_total > 0 else 0.0
    if drift < EMPTY_DRIFT_THRESHOLD:
        return True, 0
    ratios = []
    for g in established:
        first3 = sum(g["daily_visits"][:3])
        last3 = sum(g["daily_visits"][-3:])
        if first3 > 0:
            ratios.append(last3 / first3)
    drift3 = median(ratios) if ratios else 0.0
    if drift3 < QUIET_DRIFT_THRESHOLD:
        return False, 3
    if drift3 < VIRAL_DRIFT_THRESHOLD:
        return False, 6
    return False, 10


def game_score(game):
    """Breakout score for one eligible game."""
    visits = game.get("visits", 0)
    need = BREAKOUT_TARGET - visits
    if need <= 0:
        return 0.0
    daily = list(game.get("daily_visits") or [])
    if not daily:
        return 0.0
    # Live days: the trailing run with visits > 0.
    first_live = 0
    while first_live < len(daily) and daily[first_live] <= 0:
        first_live += 1
    live = daily[first_live:]
    if not live:
        return 0.0
    live_n = len(live)

    window = min(WINDOW, live_n)
    level = median(live[-window:])
    early = median(live[:window])
    growth = level / early if early > 0 else 1.0
    growth = min(max(growth, 0.2), GROWTH_CLIP)

    # Winsorized log-slope: clip each live day to 3x the live median so a
    # single spike day cannot inflate the trend, then shrink the slope
    # when it is fitted on very few live days.
    centre = median(live)
    cap = GROWTH_CLIP * centre if centre > 0 else 0.0
    clipped = [min(v, cap) for v in live]
    slope = log_slope(clipped)
    slope *= min(1.0, (live_n - 1) / 5.0)
    slope = min(max(slope, -0.15), 0.30)
    trend = math.exp(SLOPE_FACTOR * slope)

    score = level * trend * growth / need

    # Quality: favourites share and session length.
    fav_share = game.get("favorites", 0) / visits if visits > 0 else 0.0
    fav_boost = 2.5 * min(1.0, max(0.0, fav_share - 0.02) / 0.10)
    session_boost = 0.4 * min(1.0, game.get("avg_session_min", 0) / 25.0)
    score *= 1.0 + fav_boost + session_boost

    # Spike penalty: a peak far above the rest of the series means the
    # game already had its one big day.
    peak = max(daily)
    rest = [v for v in daily if v != peak] or daily
    rest_median = median(rest)
    if rest_median > 0:
        spike = peak / rest_median
        if spike > SPIKE_THRESHOLD:
            score *= 0.5 ** (math.log2(spike / SPIKE_THRESHOLD))
    return score


def rank_snapshot(snapshot):
    """Return the ranked list of game ids for one snapshot."""
    games = snapshot.get("games") or []
    is_empty, pick_count = week_kind(games)
    if is_empty or pick_count == 0:
        return []
    scored = []
    for game in games:
        if game.get("visits", 0) >= ELIGIBLE_MAX_VISITS:
            continue
        scored.append((game_score(game), str(game["id"])))
    scored.sort(key=lambda item: (-item[0], item[1]))
    ranked = []
    seen = set()
    for score, game_id in scored:
        if score <= 0:
            continue
        if game_id in seen:
            continue
        seen.add(game_id)
        ranked.append(game_id)
        if len(ranked) >= pick_count:
            break
    return ranked


def main():
    input_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    output_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(output_dir, exist_ok=True)
    for name in sorted(os.listdir(input_dir)):
        if not name.endswith(".in"):
            continue
        case_id = name[:-3]
        with open(os.path.join(input_dir, name), "r", encoding="utf-8") as f:
            snapshot = json.load(f)
        ranked = rank_snapshot(snapshot)
        out_path = os.path.join(output_dir, case_id + ".out")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({"ranked": ranked}, f)
            f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
