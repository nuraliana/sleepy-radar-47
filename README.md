# RuleScore — steady-growth radar for Roblox breakouts

[![make.fun](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![Rank](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/nuraliana/sleepy-radar-47/rank.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)
[![Reward](https://make.fun/badge/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4/nuraliana/sleepy-radar-47/reward.svg)](https://make.fun/bounty/u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4?utm_source=github&utm_medium=readme&utm_campaign=u-janzen-madsen-2-undervisited-radar-rank-the-next-3384a9d4)

A deterministic, stdlib-only Python program that ranks undervisited Roblox
games by their chance of reaching 100,000 visits within 30 days of a
snapshot.

## How it works

1. **Week kind first.** Established games (visits ≥ 25,000) act as a
   barometer for the whole week. If their total last-day visits divided by
   their total first-day visits is below 0.88, the week has no breakouts
   and the answer is an empty list. Otherwise the median per-game ratio of
   (last 3 days) / (first 3 days) sets how many games to pick: under 0.97
   is a quiet week (3 picks), under 1.15 is normal (6 picks), anything
   higher is viral (10 picks).

2. **Steady growth beats a one-day spike.** Each eligible game
   (visits < 25,000) is scored from its live days only (the trailing run
   of days with visits > 0):
   - level = median of the last 5 live days (a median, never the last day
     or the mean, so a single spike day cannot fool it);
   - growth = level / median of the first 5 live days, clipped to
     [0.2, 3.0];
   - trend = exp(10 × slope) where slope is a log-linear fit over the live
     days, winsorized at 3× the live median and shrunk when fitted on few
     days (a slope from 2 points is mostly noise), clipped to [-0.15, 0.30].
   - score = level × trend × growth / (100,000 − visits).

3. **Quality and spike guard.** The score is multiplied by a small
   engagement bonus from favourites share and session length, and divided
   down by a log-scaled penalty when the game's peak day is far above the
   rest of its series (a 32× one-day spike is cut to ~9%): games that
   already exploded have exhausted their runway.

4. **Deterministic ranking.** Games are sorted by score descending, ties
   broken by game id ascending. Each id appears at most once.

## Run

```sh
python3 main.py
```

Reads `$MAKEFUN_INPUT_DIR` (default `/input`), writes one `<id>.out`
JSON file per `<id>.in` file into `$MAKEFUN_OUTPUT_DIR` (default
`/output`). No network, no randomness, well under the 2-second per-case
limit.

## Development score

Validated with the kit's reference checker on all 13 practice cases
(ex1, p01–p12): **13/13 pass, 100/100 dev points, mean DCG 0.748**
(ex1 1.000, p01 0.469, p02 0.469, p03 0.765, p04 0.692, p05 0.494,
p06 0.531, p07 0.650, p08 0.870, p09 0.785, p10–p12 1.000). Two full runs
produce byte-identical output.
