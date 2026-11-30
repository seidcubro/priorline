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

### Not yet looked at

The training pipeline, the ingestion job, the rest of the routes, the web
app, `scheduled_update.sh` and the lab scripts. Each is its own pass.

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
| One live run with a model | Not yet |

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

1. The hourly timer firing on its own on the new code. It last fired eight
   minutes before the deploy.
2. Done: see S1.
3. The hourly job skipping, not failing, with the API container stopped (A11).
4. A backup from Drive opening and counting the same as the server.
5. A weekly reading that ends with a list.
