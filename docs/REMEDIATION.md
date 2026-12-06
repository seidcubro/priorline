# Stabilisation: every finding from the two reviews

Two reviews of the marketing work, on 30 November 2026, found 31 things. This
is all of them in one list: what was wrong, what was done, where, what test
now fails if it comes back, and how far it has been proven.

How far something has been proven is one of four things, and they are not the
same thing:

- **Tested**: a test fails if it breaks. The tests run on a throwaway record
  with the network off.
- **Rehearsed**: also run in a Linux container on a copy of the real record.
- **Live**: seen working on the server.
- **Mine to do**: needs something only I can do.

Nothing below is marked live until it has been deployed and seen.

## Could cost money or take the server down

| # | What was wrong | What was done | Where | Test | Proven |
|---|---|---|---|---|---|
| A1 | The public visit counter read a whole request into memory before checking its size | A stated length over 2,000 bytes is refused unread; a body with no stated length is read in pieces and dropped as it passes the limit; the proxy refuses anything over 5 MB | `routes/visits.py` `small_body`, `deploy/Caddyfile` | `test_limits.py`: three body tests | Tested |
| A2 | The marketing routes pointed the whole process's output at a buffer; two requests at once could lose it for good | The functions return their text; the capture is gone | `routes/marketing.py`, `health_text`, `unmatched_text`, `link`, `report(quiet)`, `dashboard(quiet)` | `test_marketing_routes_leave_the_process_output_alone` | Tested |
| A3 | Two askers could be handed the same video | Taking a job happens inside one write lock and only succeeds if the row was still waiting | `marketing_produce.take` | ten threads, three jobs, each to one | Tested |
| A4 | The weekly reading checked its budget once and could then spend several times it | Money is set aside before every turn; a turn that does not fit is not made; three turns at most; a smaller reply limit | `marketing_research.reserve`, `settle`, `weekly` | limit holds across turns; six threads for one dollar | Tested, and found short on the server: see S2 below |
| A5 | A video that failed its check reported no voice cost | Characters are counted from the scripts written since the job began, pass or fail; the usual figure when it died before writing one | `marketing_produce.spoken`, `work` | failed and hung jobs report characters | Tested |
| R1 | The weekly reading spent $0.20, kept nothing and counted as done | Every run is written down; a reply with no list is not counted as done, is tried once more, then left for the week | `weekly`, `keep_log` | no-list reply: skipped, retried, stopped | Tested. Why the first run came back empty is still unknown: its reply was not kept |
| R6 | Running `collect` by hand rendered videos | Only the scheduled task or `work` renders | `marketing_intel.sync` | a manual run starts nothing, the quiet run does | Tested |
| A13 | One odds pull could ask for every game left in the season | Twenty games a call unless `force=true` | `routes/odds.py` `refuse_if_too_many` | `test_one_odds_pull_cannot_pay_for_a_season` | Tested |
| A14 | A render that hung blocked the queue for good | Thirty minutes, then stopped and counted as a failure | `marketing_produce.work` | hung render | Tested |

## Could put something wrong in front of people

| # | What was wrong | What was done | Where | Test | Proven |
|---|---|---|---|---|---|
| A10 | The dashboard trusted any cell beginning with a span tag | Only markup this code wrote is trusted; links must be web addresses | `marketing_strategy.Raw`, `table` | a caption, a headline and a finding that try to be markup | Tested |
| R5 | "65 percent of the time" was said with no word of what the prices needed, and the gate only looked at sentences with "elite" | The rate is no longer said; the gate refuses any rate without "needed" in that sentence or the next | `build_video.rules`, `marketing_intel.unfit` | four sentences, two refused | Tested. Eight rendered videos are now in `HELD - do not post` |
| R3 | Holding one video took another whose name began the same way | Exactly its own three files | `post_outbox.belongs`, `hold`, `send` | `post_outbox.selftest` | Tested |
| R4 | Any video about Drew Lock was refused | "lock" only as the betting word | `marketing_produce.BANNED` | his name passes, "a lock" does not | Tested |
| R2 | A second try at a video was always marked failed | The video is the one written since the job began; every job has a folder of its own | `check`, `steps` | two tries, same name | Tested |
| A8 | A headline about another player with the same surname lifted the wrong pick | The whole name has to be in it | `marketing_content.heat` | Geno Star and Big Star | Tested |
| A9 | Page views could be for a namesake | Only a page that says football, or the one marked as the football player | `football_page` | Josh Allen, and a poet | Tested |

## Could corrupt the record

| # | What was wrong | What was done | Where | Test | Proven |
|---|---|---|---|---|---|
| A6 | Videos were stamped in my machine's time with no zone; the server read it as UTC | Stamped in UTC and saying so; old stamps converted on my machine and carried up by the next push | `made_now`, `as_utc`, `existed` | same instant either way | Tested |
| A7 | After a restore, tied posts had no numbers | Readings are found by the post's own id | `marketing_strategy.posts` | a video with an empty reel id | Tested |
| R7 | The same decision was recorded twice after the push | Decisions are matched by what they are; a second copy within two days is kept and marked as a copy | `decision_uid`, `same_decisions`, `absorb` | two copies, version up by one, both kept | Tested |
| R8 | One wrong setting stopped the worker every hour | Kind, range and permitted values are checked before a setting is saved | `marketing_intel.checked` | eleven bad settings refused | Tested |
| A15 | Every sync sent everything, and would fail at 2,000 videos | What is new since the last send, two hundred at a time; `push --all` to reconcile | `marketing_intel.push` | a video sent twice or older changes nothing | Tested |
| A16 | "Daily" was every twenty hours | Once per day from 11:00 UTC; weekly once per week | `marketing_run.due`, `workday` | `marketing_run.selftest` | Rehearsed |
| A18 | The caption test's baseline was not the caption in use | The caption in use is listed first | `EXPERIMENTS`, `seed` | first version equals the default | Tested |

## Smaller

| # | What was wrong | What was done | Where | Proven |
|---|---|---|---|---|
| A11 | The hourly job paged every hour while the API was down | It skips when the container is not running | `deploy/run_marketing.sh` | Mine to do: stop the container and run it |
| A12 | The tests ran nowhere | CI runs the API tests and the marketing self-test | `.github/workflows/ci.yml` | Mine to do: watch the next push go green |
| R9 | The replay script's player join was wrong, and a failed query printed as zero picks | Joined on the league id; a query that did not run prints NOT MEASURED | `lab/training/research_replay_rules.py` | Mine to do: run it again |
| R10 | Tests reached the network | One switch turns it off for every test | `OFFLINE` | Tested |
| R11 | The Claude SDK was unpinned | Pinned at 2.14.0, the version the server built with | `requirements.txt` | Tested by the image building |
| R12 | An argument nothing read | Removed | `marketing_research.spent` | Tested |
| R13 | A player with no graded picks gave a bare key error | A plain message | `build_video.record_for` | By reading |
| A17 | Two empty stray folders | Removed. The 70 MB database dump is still in the project folder | | Mine to do: move the dump |

## Not fixed, and why

- **The Instagram token can still post, message and manage ads.** Only I can
  make a new one. Made through Instagram Login it has only the read
  permissions and renews itself.
- **Token renewal has never run against a live token.**
- **Why the first weekly reading came back empty.** The reply was not kept.
  The next run will be.
- **The quarterback rule in the replay** is measured only once the script is
  run again.
- **The short-line rule cannot be replayed.** Which linemen were out was not
  stored for earlier weeks.

## The rest of the repository, one pass at a time

### Pass 1: `routes/jobs.py`, read whole on 30 November 2026

This is the feature builder, the label job and the status override. Load
assumed: me, and one scheduled job at a time. Every table it joins is keyed
on what it is joined by, so no game is counted twice in a window, and the
write endpoints all sit behind the admin key, which fails closed.

| # | What was wrong | What was done | Test | Proven |
|---|---|---|---|---|
| J1 | Marking a player out picked one silently when two players had exactly the same name. The check only refused partial names | Two exact matches are refused with both listed; `team=` narrows it | `test_jobs.py`: same name refused, one exact taken, none is 404 | Tested |
| J2 | The label job rewrote every labelled row of a market, all seasons, on every run, to the value it already had | Only rows whose label would change are written | None: it is one line of SQL and needs a database to test | Exists |
| J3 | Nothing in the file had a test | The three parts that need no database have one: who a name means, which games count for a window, and the serving row | `test_jobs.py` | Tested |

Found and left alone, with the reason:

- **The builder is one function of 1,480 lines that reads, computes and
  writes.** The window rules (season only, the snap floor, a starter
  borrowing his team's games) cannot be tested without a database because
  they are in the middle of it. Pulling them out is right and I will not do
  it blind: it has to be done against a restored database, with the feature
  table compared before and after, row for row.
- **About sixty lines compute or select things nothing reads**: the
  receiving-defence lists near the end of the receiving block, and the joins
  to `team_defense_rec` and `team_defense_rec_rolling` behind them. One of
  them is an all-time average that includes games after the one being
  predicted, so it must never be wired in. Removing them changes no feature.
  Same condition as above.
- **One insert per row.** Slow, not wrong.
- **"Today" is the server's day, which is UTC.** During a Sunday or Monday
  night game the builder already thinks it is tomorrow and stops writing
  that game's serving row. The row from the last build is still there, so
  nothing is lost.

### A database to test against

The September dump restores into a throwaway Postgres container on my
machine: 76,908 stat lines to 14 September 2026, 162,930 feature rows. The
tests in `services/api/tests/integration` run the real feature builder and
label job against copies of it, and never write to the copy they are given.
They take several minutes and do not run in CI. How to stand it up is at the
top of `test_feature_builder_db.py`.

This is the fourth kind of proof, beside tested, rehearsed and live:
**run against a real database**.

### Pass 2: does a feature row know the future? Run on 30 November 2026

Two questions, asked of the builder itself and not of my reading of it.

**Does a row use anything that happened after its game?** Build the
features; then delete everything after 10 November 2025 from a copy and build
again. Every row for a game on or before that date has to come out the same.

**Does a row use what happened in its own game?** In the cut copy, rewrite
the box score, snap counts, expected-opportunity and play data of the last
week's games and build a third time. The rows for those games must not move.

| Market | Rows, future removed | Result | Rows, own game rewritten | Result |
|---|---|---|---|---|
| rec_yds | 15,595 | identical | 246 | identical |
| rush_att | 13,703 | identical | 210 | identical |
| pass_yds | 1,907 | identical | 29 | identical |
| any_td | 17,502 | identical | 275 | identical |
| pass_td | 1,907 | identical | 29 | identical |
| recs | 15,595 | identical | 246 | identical |
| rush_yds | 13,703 | identical | 210 | identical |
| rush_td | 13,703 | identical | 210 | identical |
| rec_td | 15,595 | identical | 246 | identical |
| pass_att | 1,907 | identical | 29 | identical |
| pass_completions | 1,907 | identical | 29 | identical |

The last five rows were run on 6 December 2026. That is every market.

**What these tests do not prove (P1, open).** They prove a row uses nothing
dated after its game. They do not prove a row uses only what was known when
a prediction was made. Three things in a row describe the row's own game and
are stored once, as they finally stood (`jobs.py` lines 770 to 914):

- the spread and total, which in the nflverse schedule are the closing ones;
- the player's injury designation, which is the final report of the week;
- the depth chart and the team's count of players out, likewise final.

A model is trained on those. A board built on a Tuesday has an early line
and no injury report at all. So the model is trained on better information
than it is served for any board built before the final report, and nothing
in the feature table can show it, because the table only ever held the final
values. This is a gap between training and serving, not the result leaking
into its own prediction. It is smallest for the last board before kickoff,
which is the one the record now grades. Closing it needs the line and the
report saved as they stood on each build, which only starts from the day it
is built: there is no history to recover. Not fixed. Not measured.

And the check on the check: rewriting the week BEFORE the last one, which
those rows are built from, changed 27 of 29 of them across 56 features. So
the comparison can fail, and did not.

What this proves: the builder, at lookback 8, takes nothing from after a
game or from the game itself, in the markets above.

What it does not prove, and I have not checked:

- **That what is in the tables was known before kickoff.** The spread and
  total for a played game are the closing ones. The injury row is the final
  report. The depth chart is that week's. Each is a pre-game fact, but the
  board is built days earlier with whatever those were at the time, so the
  model is fitted on slightly later information than it is served.
- **The step that refreshes a row when the board is built**
  (`apply_current_context`). It is in `build_prop_edges.py`, not here.
- **The models, calibrators and tier cuts.** Whether any of those were fitted
  on games they are then scored on is a separate question and is the next
  pass.

Other things run against the database:

| # | What | Result | Proven |
|---|---|---|---|
| J2 | The label job, run twice, then with 300 labels blanked and 7 made wrong | Wrote 0, then exactly 307, labels back to what they were, then 0 | Run against a real database |
| J1 | Whether two players really share a name | They do: Lamar Jackson, Josh Allen, Justin Jefferson, DeVonta Smith and nine more priced players each share a name with another player in `players`. Marking any of them out could have marked the other | Run against a real database |
| D1 | Two stat lines for one player and date; two players for one id; two graded picks for one player, game and market; a label with no stat line behind it | None of any | Run against a real database |
| D2 | A graded pick matched to the same-named other player | None: on every one of 155 picks on a shared name, the other player had no stat line that weekend. The match is by name and nearest date, so this holds only while the other one is a defender | Run against a real database |

### Pass 2: `train.py`, read whole

| # | What was wrong | What was done | Test | Proven |
|---|---|---|---|---|
| T1 | The held-out split was cut by row count, so it usually fell in the middle of a game day: players from a game on the training side, their team-mates from the same game on the test side. The scores it reports were a little kind | Cut between two days | 20 rows over three days: no day on both sides. On rush_att the training side went from 12,382 rows to 12,377 and R2 from 0.7437 to 0.7438, so the effect on this market is nothing | Run against a real database |
| T2 | A trial of the live model family with `ACTIVATE_MODEL=0` wrote over the live model's file and its recorded scores, while printing that the active model was unchanged. The file is named for the family and a family's settings come from the environment, so any such trial had the live file's name | A trial of the live family is written beside it as `..._trial` and the registry is not touched | A trial and then a normal run of `ridge_v2` on rush_att: the first left `trained_models` as it was, the second updated it | Run against a real database |

Found and left alone:

- **Two things `train.py` can add to a model that the board cannot
  compute.** A `target_share` column it derives itself, and the
  `__absent` columns from `MISSING_INDICATORS`. The board fills any feature
  it does not have with zero, so a model trained with either would be served
  a constant. Neither is live: no feature row has the `targets_mean` the
  first needs (0 of 162,930), and the second is off by default. They are
  traps, not faults. I have not removed them.
- **The scores shown for a model are from the split its family and settings
  were chosen on.** That makes them optimistic by an amount I have not
  measured. It bears on the R2 beside a projection, not on the record.
- **No test in CI covers training.** It needs a database. The integration
  tests are where that belongs.

### The record: which board does it grade?

`grade_edges.py` takes one row per player, game and market out of every
board built that week, ordered by best bet, then expected value, then id.
Time is not in that order. So the record may hold the build where a pick
looked best at any point in the week, and its price, side and tier then,
and not what was on the board on game day. I do not know how often the two
differ: the dump has twelve rows of board history.
`lab/training/research_record_snapshot.py` measures it on the server,
read-only.

Run on the server on 6 December 2026, on 4,517 graded live picks of 2026.
A pick is on a median of one board and at most four. No pick was recorded
from a board built after kickoff. The record's row is not the last board's
row in 15.3% of picks: another line in 6.6%, another price in 13.9%,
another tier in 2.3%, the other side in 0.5%. The record's price needs less
than the last board's did in 9.9%.

| | Picks | Hit | Needed | Hit less needed |
|---|---|---|---|---|
| Elite, as the record has it | 389 | 53.5% | 56.9% | -3.4 |
| Elite, graded at the last board | 373 | 54.4% | 57.2% | -2.8 |
| Strong, as the record has it | 610 | 57.0% | 57.9% | -0.9 |
| Strong, graded at the last board | 581 | 55.9% | 58.0% | -2.1 |
| Every tier, as the record has it | 4,517 | 52.0% | 54.4% | -2.3 |
| Every tier, graded at the last board | 4,517 | 51.7% | 54.5% | -2.8 |

So it is a finding. Over every pick the record reads about half a point
better than what was on the board at kickoff, and strong reads more than a
point better. Elite goes the other way, on 36 picks that are elite in one
and not the other, which is too few to read.

**Changed on 6 December 2026: the record now grades the last board.**

Reading the builder to make the change showed I had the cause half wrong.
History does not keep every board. It keeps one row per prop per book,
refreshed on each build while the book still posts the prop and frozen when
it stops. So the stale row is a book that pulled the prop early in the week
and left its price behind. The snapshot script above also told boards apart
by when a row was first seen, not when it was last refreshed, so its numbers
are close to the truth and not the truth. The dry run below is the real
count.

What the job does now (`GRADE_POLICY=last_board`, the default): of the rows
for a prop, only those refreshed on the last board it appeared on before
kickoff are eligible, and the best of those is taken in the order the site
shows them. Every row it writes is stamped with the policy. The first run
copies the record as it stood into `prop_edge_results_before_last_board`,
once. `prop_edges_history` is never written to. Running once with
`GRADE_POLICY=best_of_week` puts the old record back.

    python grade_edges.py --preview-policy          # what would change; writes nothing
    python grade_edges.py --preview-policy --all    # every changed pick

| Test | Proven |
|---|---|
| Two books on one prop, one pulled four days early at a better price: the record takes the one still posted; the dry run leaves no table, column or row behind; twice is the same as once; the old rule gives the old row back; history is byte for byte the same throughout | Run against a real database (`tests/integration/test_grading_db.py`) |
| The dry run on the server, 6 December 2026 | Live: 148 picks would change, none graded for the first time |
| The first real run on the server | Not yet |

The dry run, on 4,836 graded live picks: 145 of the 148 take another price,
67 another line, 39 another tier, 9 the other side, and 14 turn a win into
a loss or a loss into a win. Every pick together stays at 51.8% against
54.3% needed. Elite goes from 491 picks at 53.2% against 55.7% to 479 at
53.2% against 55.9%; strong from 654 at 56.3% against 57.6% to 648 at 56.3%
against 57.7%. So the old rule flattered the record by about a tenth of a
point of needed rate, not the half point the snapshot script suggested.
The change is right and it is small.

Not done, and it should be said: the site still has one record. A separate
record of only what was posted to Instagram, at the price in the post, does
not exist yet. The posts are in the marketing record with their prices, so
it can be built from what is already kept.

### The quarterback rushing rule

The 43 picks at 65.1% are the games the rule was chosen on. The rule went
live on 27 November 2026, so every one of them is before it, the two lines
it uses were picked looking at them, and other rules were tried and dropped
along the way. That record flatters the rule by an amount nobody can
measure and is not quoted anywhere.

What counts is what it does from 27 November. `eval_rules.py` already graded
it apart on every scheduled run, as a count and a rate. It now also gives the
interval with weeks kept whole, units at the posted prices, how much of it is
one or two quarterbacks, each market, and the first half against the second.
Under 40 picks it gives the count and says nothing can be concluded. On the
two seasons of reconstructed picks in the dump, 36% of them were Jalen Hurts
or Lamar Jackson, so concentration is a real question for this rule.

Not measured, and said so in its output: the closing line. Prices are read
when a pick is posted and not again at kickoff.

### How good the picks are: the live season, 6 December 2026

`lab/training/research_performance.py`, read-only, on the public record as
it stood before the grading change: 4,834 graded live picks of 2026. Units
are one a pick at the recorded price. Intervals resample whole weeks.

| | Picks | Hit | Needed | Units | Return | Hit less needed, 95% |
|---|---|---|---|---|---|---|
| Elite | 490 | 53.3% | 55.8% | -20.3 | -4.1% | [-6.5, +1.2] |
| Strong | 654 | 56.3% | 57.6% | -21.3 | -3.3% | [-4.8, +2.0] |
| Medium | 485 | 49.9% | 55.2% | -48.7 | -10.0% | [-8.7, -0.4] |
| Small | 3,205 | 51.0% | 53.2% | -125.5 | -3.9% | [-3.6, -0.9] |
| Every pick | 4,834 | 51.8% | 54.3% | -215.8 | -4.5% | [-4.0, -1.0] |
| Overs | 1,563 | 49.9% | 55.3% | -155.9 | -10.0% | [-8.5, -2.6] |
| Unders | 3,271 | 52.7% | 53.8% | -59.9 | -1.8% | [-3.4, +0.8] |

What it says, plainly:

- No tier and no market beat its prices. The best are catches (-1.4) and
  touchdown passes (-1.5), both with intervals that hold zero. Elite
  touchdown passes are +1.2 on 59 picks, which is too few to call anything.
- The chance I quote is no better than the chance the price already implies:
  Brier 0.2483 against 0.2483, skill -0.01%. Both beat a coin.
- A quoted chance runs high. Picks quoted above 65% came true 62.2% of the
  time, and above 60% they came true 58.7%.
- The tiers do not order. Elite out-hit strong in 5 weeks of 13.
- The loss is on the over side, as every earlier look said.
- No row leans on one player: the most-picked player is 1% of a tier.

Credible: nothing yet. Inconclusive: catches, touchdown passes, unders.
Under its price with an interval clear of zero: overs, medium, small,
receiving yards, completions. This table differs from the site's elite line
(404 picks) because the site shows today's rules applied back and this is
what was recorded at the time; both are labelled as what they are.

Not measured, because the record does not hold it: results by hours before
kickoff, by model version, and against the closing price.

### Not yet looked at

The calibrators and tier cuts, `build_prop_edges.py` (3,081 lines),
`build_projections.py`, the quantile models, the ingestion job, the rest of
the routes, the web app, `scheduled_update.sh` and the lab scripts.

## Seen on the server, 30 November 2026

Deployed as `b328235` at 03:28 UTC. What I ran and what came back:

| Check | Result | Covers |
|---|---|---|
| CI on the push | Green, 59 seconds | A12 |
| API image rebuilt with the pinned SDK, container healthy | Yes | R11 |
| Ten megabytes posted to `/api/v1/visits` | `413` from the proxy | A1, the proxy half. The in-app limit is still only tested |
| Hourly job with `stop` on | All eleven steps ok; `angles`, `reading` and `queue` each said `off` | stop switch, A16 |
| `stop` set to false from my machine | The worker was handed one job | stop switch |
| `push --all` | 26 videos, 21 findings, 3 ties sent; counts agree. The server has more readings and account rows because it collects its own | A6, A15 |
| One voiced video through the queue | Made in 30 seconds and in the outbox | R2. The ledger line for it has not been looked at yet |
| Replay script | The quarterback rule was measured this time | R9 |
| One weekly reading | Wrote its log, said why it kept nothing, spent $0.84 | R1, A4 in part |

### What the weekly reading showed

It stopped on `max_tokens`: the model used its whole reply allowance before
it reached the list. That is very likely what happened to the first run too.
It is a fault and it is not fixed. Two things follow from it:

- The run cost $0.84. The amount set aside for one turn is $0.68, so either
  it took two turns or one turn read more than the 120,000 tokens I assumed.
  If it was one turn, the amount set aside is a guess and not a ceiling, and
  A4 is not as closed as the test says. The log settles which.
- It will try once more. Until the reply allowance is fixed, that second try
  would most likely spend the same again for nothing.

### What its log said, and what was done

One turn. Eight searches, 78 pages, 147,498 tokens read, 8,715 written
against a reply limit of 6,000. It was ten findings into its list when the
room ran out, so the list never closed and nothing was read from it. Two
faults, both mine:

| # | What was wrong | What was done | Test | Proven |
|---|---|---|---|---|
| S1 | A list cut off part way was treated as no list, so a paid reply was thrown away | Finished findings are read out of a cut-off list; the reply limit is 10,000; the model is asked for three to six findings and short fields; `marketing_research.py again <log>` reads a kept reply again for nothing | a reply cut inside its second finding keeps the first; a kept log read again spends nothing | Live: the paid reply of 30 November read again gave 4 findings checked against their pages and 3 kept as unproven, for nothing |
| S2 | The $0.68 set aside for a turn was a guess. The turn cost $0.84, and with the $0.20 of the first run the day ended at $1.04 against a limit of $1.00 | What is set aside now follows what was measured, with a margin: 28,000 tokens a search and half as much again as the reply limit, $0.95 at five searches. Searches a week are five, not eight. A turn that still goes over says so in its result and its log | a turn that reads three times the allowance reports it; one turn at the shipped settings fits under the day's limit | Tested |

S2 is a smaller fault made honest, not a fault removed. Nothing I can send
caps what a search turn reads, so the day's limit can still be passed by
the amount one turn overruns its allowance. A4 is corrected to say that.

The voice ledger shows $0.10 for the one video made, which is the estimate
at $0.30 a thousand characters, not ElevenLabs' bill.

### The reading rebuilt as stages (S3)

S2 could not be closed inside the old design: a model that searches for
itself reads as much as the search hands it. So the weekly reading no longer
lets a model search. `marketing_research.py`, all of the weekly section:

| Stage | Who does it | What bounds it |
|---|---|---|
| Find pages | Code: eight public feeds, each checked to answer | A fixed list |
| Fetch | Code | Ten pages a run, a megabyte each, public addresses only, redirects checked |
| Drop repeats | Code: the same words under another address | |
| Choose what to read | Code: a word score on the headline | Under 4, not fetched |
| Cut to the part that matters | Code | 5,000 characters a page |
| Read one page | Cheap model, one call a page, no tools | 900 tokens out |
| Check quotations | Code, against the words as fetched | Not on the page: unproven, moves nothing |
| Weigh | One call, sees only checked findings, may only choose among them | 20 findings in, 2,500 tokens out |
| File | Code | |

What is guaranteed and what is estimated, kept apart:

- **Guaranteed here:** how many calls, how many bytes each is sent, the most
  each may write. A token is at least a byte, so the most a call can cost is
  worked out from those and set aside first. It is a ceiling.
- **Estimated:** the price of a token, from a list in the file. If the list
  is wrong the ledger is wrong in proportion.

A whole week's ceiling at the shipped settings is about one cent, against
$0.84 for the run it replaces. Every reply is kept whole in the record for a
year. A run that stops part way is carried on by the next one: a fetched page
is not fetched again and a read page is not paid for again.

What it gives up: it reads what eight publishers put in their feeds. It does
not go looking, so it will not find what a search would, and it sees nothing
about what other accounts post. Most of the eight sell social media tools,
and every finding from one says so.

| Test | Proven |
|---|---|
| Three listed, one fetched, the repeat dropped, the off-subject one never fetched; the page's own instructions are not followed; a quotation not on the page is unproven; no call costs more than its ceiling even written to its limit; a second run pays for nothing; a failure at the last stage resumes there; no money, no call; local addresses refused | Tested |
| The free stages against the real feeds, no model: 155 listed, 6 fetched in 8 seconds | Run on my machine |
| One live run with a model, 6 December 2026: 125 new on the feeds, 8 fetched, 8 read, 2 findings kept, 1 unproven, $0.0053, no call over its ceiling | Live |

That run also showed a fault. Seven of the eight page replies stopped at
their 900 token limit, so most pages gave nothing. The limit is now 2,500
(a week's ceiling is still about two cents) and `calls` prints how long each
reply was. Whether 2,500 is enough is not known until the next run, and why
a two-finding reply ran past 900 is not known either: the `chars` column on
the next run answers it.

A cut reply is no longer a reading. The page is marked `cut`, nothing is
taken from that reply, and it is read once more on the next run without
being fetched again. A page cut twice keeps what could be read of the second
reply and is never read a third time, so the most a bad page can cost is two
ceilings. The seven pages cut on 6 December are picked up by the same rule.
Tested in the self-test; not yet seen on the server.

### What the replay showed

| Elite tier | Picks | Hit | Needed | Hit less needed |
|---|---|---|---|---|
| As the site has it | 370 | 58.1% | 59.1% | -1.0 [-6.4, +3.6] |
| With quarterback rushing unders | 413 | 58.8% | 58.4% | +0.4 [-4.5, +5.0] |
| With passing touchdowns at 60% | 452 | 59.5% | 60.1% | -0.6 [-5.5, +4.1] |
| With both | 495 | 60.0% | 59.4% | +0.6 [-4.0, +4.8] |

The 43 quarterback unders the rule adds went 65.1% against 52.4% needed,
+12.7 [+0.6, +26.7]. Forty-three picks. Every interval on the tier itself
still holds zero. Nothing on the site was changed.

## Still to be seen on the server

1. Done, 6 December 2026: the hourly timer fired on its own at 17:20 UTC on
   the new code.
2. Done: see S1.
3. The hourly job skipping, not failing, with the API container stopped (A11).
4. A backup from Drive opening and counting the same as the server.
5. A weekly reading that ends with a list: done by hand on 6 December. Not
   yet seen from the timer, and not yet with whole replies.
