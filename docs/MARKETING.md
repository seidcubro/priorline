# How the marketing works

The site grades its own picks in public. This is the same idea turned on the
marketing: every video is recorded, every post is measured at fixed ages, what
is known is kept apart from what is guessed, and nothing changes how videos
are made until the numbers say it should.

Posting is done by hand. Nothing here posts, comments, messages or follows.

None of it touches the prediction models. It reads the public API to quote
the record and to see the board, and that is the whole of the connection.

## Where each part runs

| Part | Runs on | Why there |
|---|---|---|
| The record (`marketing.db`) | the server, in `/opt/priorline/marketing` | so it is read every hour whether or not my machine is on |
| Reading Instagram, trends, the day's plan, the report, the dashboard | the server, hourly, `priorline-marketing.timer` | same |
| Counting site visits | the server, in Postgres | it is part of the site |
| Making videos | my machine | it needs the fonts, the photographs, the beat and the voice key, and a render is minutes of CPU |
| A copy of the record | Drive, pulled by my machine when it is on | so there is a copy that is not on the server |

My machine tells the server about each video as it is made and asks it which
version to make next. If the server cannot be reached the video is kept
locally and `python scripts/marketing_intel.py push` sends it later. Sending
the same video twice changes nothing.

## The files

| File | What it is |
|---|---|
| `scripts/marketing_intel.py` | the record, Instagram, matching a reel to its video, tokens, backups |
| `scripts/marketing_strategy.py` | experiments, captions, the knowledge base, the report, the dashboard |
| `scripts/marketing_content.py` | who is being talked about, yesterday's board graded, what to make today |
| `scripts/marketing_run.py` | the hourly clock on the server |
| `services/api/app/routes/marketing.py` | the door between my machine and the record |
| `services/api/app/routes/visits.py`, `apps/web/src/lib/visits.ts` | counting visits |
| `deploy/systemd/priorline-marketing.*`, `deploy/run_marketing.sh` | the timer |

## Setting it up on the server, once

1. Put two secrets in `/etc/priorline/env`: `MARKETING_TOKEN` and `VISITS_TOKEN`
   (`python -c "import secrets; print(secrets.token_urlsafe(32))"` makes one).
2. Make the folder and copy the record and the Instagram token into it from my
   machine: `marketing/.cache/marketing.db` and `marketing/.cache/instagram.json`
   go to `/opt/priorline/marketing/.cache/`.
3. Recreate the API so it sees the folder and the secrets, then install the
   timer: `sudo sh deploy/install_units.sh`.
4. On my machine, save `marketing/.cache/server.json`:
   `{"api": "https://api.priorline.io/api/v1", "key": "<MARKETING_TOKEN>"}`.

From then on the hourly task on my machine stops reading Instagram itself. It
pushes videos up and pulls the record, the dashboard, the report and the plan
down to `PriorLine Marketing Record` on Drive.

## What happens each hour

`marketing_run.py` does whatever is due and writes each piece in the `jobs`
table with how it went.

| Piece | How often | What it does |
|---|---|---|
| collect | every hour | every post on the account, its numbers if it has reached a new age |
| dashboard | every hour | writes `reports/dashboard.html` |
| board | daily | remembers today's elite and strong picks, grades the ones that have been played |
| trends | daily | Sleeper adds and drops, Wikipedia page views, ESPN headlines |
| plan | daily | ranks what could be made, keeps the top eight |
| backup | daily | a dated copy of the record, fourteen kept |
| report | weekly | `reports/YYYY-MM-DD.md` |

Two runs cannot overlap: the second leaves at once. A run stopped half way
loses nothing, because a piece is only marked done when it is done. A piece
that fails is written down and the ones after it still run. If Instagram has
not answered for six hours running the unit fails once, which pages me once.

## Reading Instagram

A post's numbers are kept once at each of 1, 6, 24 and 72 hours, 7 days and 30
days. The age a reading stands for is the last mark the post had passed when
it was read, and the true age in hours is stored beside it. A reading missed
because the box was down is taken late and labelled with its real age. It is
never written as if it had been taken on time, and a day-old reading taken
after 48 hours is left out of comparisons.

A reel is tied to its video by Instagram's own id for it, once, for good. It is
found the first time by the caption written beside the video, then by the
player and the date. When two videos could be the post, neither is taken and
`unmatched` lists both. A reel posted under words of my own is marked `own
words` and is not counted as a reading of any caption style.

The token needs two permissions and should have no others:
`instagram_basic` and `instagram_manage_insights` (with `pages_show_list` and
`pages_read_engagement` when it comes through a Facebook Page). `health` lists
anything more.

Renewal depends on how the token was made, and only one way is hands-off:

- **Instagram Login** (the token starts `IG`): renews itself. This is the one
  to use.
- **Facebook Login** (starts `EAA`): renews itself only if `app_id` and
  `app_secret` are in `instagram.json` and the token belongs to that app.
  A token made in the Graph API Explorer belongs to the Explorer and cannot be
  renewed or even have its end date read. It simply stops, and I am told when
  it does.

I have not been able to test renewal against a live token of either kind. The
two calls are the ones Meta documents. Treat the first renewal as unproven
until `health` shows a new end date.

## Trying things

One thing is tried at a time, in this order: the opening line, the length, when
the pick is said, the caption, where the caption points. A reel reaches about
fifteen people, so five things at once would take years to separate. The next
opens when the one before is decided. Format is watched alongside, never
assigned, because the games decide whether there is a receipt to make.

While something is open its versions are kept within one video of each other,
and the choice inside that is random. Readings are compared at a day old and
only inside the formats the thing applies to. Nothing is compared until each
version has 8 posts and 300 people reached. That bar is for showing an
interval at all. It is not significance, and the report says what the
interval does and does not rule out.

Balanced assignment does not remove everything else that differs between two
posts: the player, the game, the hour it went up. The report shows the hours
and days each version was posted on, and a decision is mine to make with that
in front of me. Nothing changes a default by itself. `decide` records the
change, the reason and the numbers at the time, and `rollback` undoes it.

## What is known

Six drawers: validated on our own account, preliminary on our own account,
hypotheses nobody has tested, what outside sources report, tested and
rejected, retired. Everything carries its source, the date, the evidence, its
limits and what to test. Moving something to validated needs the reason
written down. `marketing/knowledge.md` is the whole of it, written again
whenever it changes.

Outside research does not become a rule. It becomes a hypothesis with a test
attached.

## What to make

`marketing_content.py plan` ranks every subject there is: picks about to be
played, picks just graded (right and wrong), a day with enough graded picks
for a receipt, a day with several elite picks ahead, numbers on the board at
one end of the league, and standing lessons and pages of the site.

Each is scored on six things with fixed weights: how much the player is being
talked about and how well known he is, how soon the game is or how recent the
result, how strong the pick's tier is, whether it has been covered already,
how short the last two weeks are of that format, and what it costs in voice.
The list takes no more than two of a format and one of a player.

The format mix it steers toward is a starting point I was given, not something
measured. It chooses subjects only. The side, the line and the tier of a pick
come from the board as published, and a subject with no pick behind it is
made as a statistic or a lesson.

Who is being talked about comes from three public sources: Sleeper's trending
list, Wikipedia page views, ESPN's headline feed. They say who is on people's
minds. They say nothing about what anyone watched.

## The formats

| Format | Made with | Length |
|---|---|---|
| pick | `build_video.py <folder>` | about 55s, or about 30s with `--arms length=short` |
| called | `--called "Name:market"` | about 55s |
| miss | `--missed "Name:market"` | about 45s |
| receipt | `--receipt` | about 65s |
| best | `--best` | about 70s |
| stat | `--card stat --say "..."` | about 12s |
| lesson | `--card lesson --say "..." --title "..."` | about 20s |
| product | `--card product --say "..." --title "..."` | about 20s |

## What a caption and a video may say

- PriorLine or our model. Never I.
- The number against the pick is always said, in the video and under it.
- The elite hit rate is never given without how many picks it is on and what
  their prices needed, and it is described as today's rule applied back over
  the season, because that is what it is.
- No claim of profit. A hit rate is not a profit.
- Every post carries the 21+ line and the helpline.

`python scripts/marketing_intel.py claims` lists videos already made whose
voice gives the elite rate without its sample. Those are to be made again
before they are posted.

## Counting visits, and its limits

The page sends the path, the referring site, any tag on the link, whether the
screen is narrow, and how long the page was open. The server adds a code for
the visitor, made from the IP address, the browser description and a salt.

- The address and the description are not stored in the visits table.
- The salt is replaced each week and the old one deleted.
- Nothing is kept in the browser. No cookie, no localStorage.
- A browser sending Global Privacy Control or Do Not Track is not counted.
- Rows are deleted after about 400 days.

What that does not make it:

- **It is a pseudonym during its week, not anonymity.** While the salt exists,
  someone with the salt and an address could work out that address's code. The
  API's own access log and the proxy's hold addresses and times until they
  rotate. Once the salt is deleted the link cannot be remade.
- **A visitor is counted once a week.** Over 28 days the same person can be
  counted four times, and two people behind one address with the same browser
  are one.
- **Returning means two days in one week.** Nothing can say a visitor came
  back the week after.
- **Instagram is undercounted.** Taps from inside the app usually arrive with
  no referrer and are counted as direct. Only a tagged link is a count to
  trust: the bio link should be
  `https://priorline.io/?utm_source=instagram&utm_campaign=bio`.
- **A session is a page load.** A reload starts a new one.

## The three records of how the picks did

They answer different questions and are never to be mixed in one sentence.

| Record | Where | What it is |
|---|---|---|
| Published | `/record/by_tier?source=live` | what was posted, at the tier it carried then |
| Backtest | `source=backtest` | what a model refit on earlier seasons would have picked |
| Current rule, applied back | `/record/replay` | this season's picks tiered by today's ranking rule |

`/record/replay` now carries a `basis` field saying exactly that, and naming
the two newer rules it does not apply back: the passing-touchdown lift and the
short-line carries lift. Each needs something that was not kept for earlier
weeks. Until they are replayed properly, the figure is the ranking rule's
record and says nothing about those two.

## What is not built

- **A weekly research pass that reads and judges.** The daily trends are
  automatic. Reading what other accounts do and writing down what it means
  needs a person or a language model, and the server has neither. The first
  pass was done by hand on 29 November 2026; `marketing_strategy.py research`
  lists the standing questions.
- **Videos made without me.** The plan gives the command for each. A render
  spends voice credits, so starting one stays mine.
- **Formats:** player and matchup comparisons, model against the usual
  expectation, the weekly report as a video, model updates.
- **The two newer elite rules in the replay.**
- **Profile visits and the retention curve per reel.** Instagram does not
  give them through the API.
