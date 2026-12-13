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
| `scripts/marketing_research.py` | the daily and weekly reading of the market, through the Claude API, with a spending ledger |
| `scripts/marketing_produce.py` | the production queue on the server and the worker on my machine |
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

In this order, because each feeds the next:

| Piece | How often | What it does |
|---|---|---|
| collect | every hour | every post on the account, its numbers if it has reached a new age |
| board | daily | remembers today's elite and strong picks, grades the ones that have been played |
| trends | daily | Sleeper adds and drops, Wikipedia page views, ESPN headlines |
| angles | daily | a cheap model reads the trends beside the board and says which subjects have a reason today |
| reading | weekly | a stronger model searches the public web and writes findings with their sources |
| learn | daily | reads every open experiment and changes how videos are made only if the bar is cleared |
| plan | daily | ranks what could be made, keeps the top eight |
| queue | every hour | puts the day's videos in line for my machine, inside the budget |
| report | weekly | `reports/YYYY-MM-DD.md` |
| backup | daily | a dated copy of the record, fourteen kept |
| dashboard | every hour | writes `reports/dashboard.html` |

A piece that says it was skipped (no key, over budget, switched off) is not
counted as done and is tried again the next hour.

Once a day means once per day: the first run after 11:00 UTC, six in the
morning Eastern. Once a week means once per week, from Monday.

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
| lesson, product, model, update | `--card <kind> --say "..." --title "..."` | about 20s |
| versus (his recent run against our number) | `--card versus ...` | about 17s |
| compare (two players, one market) | `--card compare ...` | about 20s |
| weekly (the week's elite picks, graded) | `--card weekly ...` | about 25s |

`--seconds N` aims a pick video at a length. The least important parts go
first and sentences are trimmed after that. The opening, the first number, the
case against and the pick always stay, which puts the floor near 30 seconds.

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

## Reading the market

`marketing_research.py` runs on the server and needs `ANTHROPIC_API_KEY` in
`/etc/priorline/env`. Without it both jobs say so and everything else carries
on.

- **Each morning** `claude-haiku-5-5` is given the board, the fantasy adds and
  drops, the look-ups and the headlines, and asked for at most five subjects
  with a reason a fan would stop today. A subject is kept only if the name is
  really on the board or in the trend rows. What is kept sits beside the trend
  counts, where the plan already looks, and shows up in a subject's reason as
  "this morning's read".
- **Each week** `claude-opus-5-5` searches the public web against the standing
  questions and reports findings. A finding must cite a page the search
  returned in that same run, fill in its evidence, limits and confidence, and
  quote the page. The page is then fetched and has to contain the quotation.
  If it does, the finding is kept. If the page cannot be read or does not say
  it, the finding is kept as unproven and may not move anything. The rest are
  dropped and counted.

Every weekly run writes `reports/research-<date>-<time>.json`: how each turn
ended, what it cost, the pages returned, the reply, and what happened to each
finding. A reply with no list in it is not counted as done, is tried once
more the next day, and is then left for the week.

What it writes goes in the `external` drawer and stays there. A finding may
say which format it bears on and which way; the plan then moves that format by
two hundredths of a point at most, against a tenth for something measured on
our own account. Reading can nudge. It cannot outvote the board.

Money is set aside before each call, for the most that call could cost, inside
one write lock, so two jobs cannot both be given the last dollar. Afterwards
the amount set aside is replaced by what the call reported using. A call that
fails keeps the whole amount against the budget, because whether it was
billed cannot be known from here. The weekly reading sets money aside turn by
turn and stops when a turn does not fit.

What cannot be measured exactly: the price of a web search is an estimate of a
cent, and the voice is priced from characters at a rate I set, not from the
voice service's bill.
The limits are `research.max_spend_per_day` and `research.max_spend_per_month`.

Neither job has been run against the live API from here: the tests use a
stand-in. The first real run is the proof. Look for `angles` and `reading` in
`sh deploy/run_marketing.sh --status`.

## Making videos without being asked

The server keeps a queue. Each hour it takes the day's plan in order and
queues what the settings allow and the budget covers. My machine takes from
the queue whenever its hourly task runs, renders, checks the result and puts
it in the Drive outbox. Posting is still by hand.

Rendering stays on my machine on purpose. A video is 1,800 full-size frames
drawn one at a time; the server is a small shared box that retrains every
model on Tuesday and rebuilds the board every hour. The beat, the fonts and
the photograph cache are also only on my machine. The queue is what makes
that safe: it lives on the server, so nothing is lost while my machine is
off, a video taken and not finished within three hours goes back in line, and
one that fails twice is marked failed and shown on the dashboard.

Before a video reaches the outbox it is checked: it exists, it runs between 6
and 90 seconds, it has a caption with the 21+ line and without `I` or an
exclamation mark, its script is kept beside it, it does not quote the elite
rate without its sample and what the prices needed, and it uses none of the
words the rules forbid. One that fails is moved to `HELD - do not post` with
a note saying why. The same check runs on anything sent to the outbox by
hand.

My machine needs `marketing/.cache/produce.json`:
`{"engine": "eleven", "music": "<path to the beat>"}`.

## Settings

`python scripts/marketing_intel.py config` shows them. To change one:
`python scripts/marketing_intel.py config set production.max_videos_per_day 3`.
A key that does not exist is refused, so a typo cannot quietly turn a limit
off. They live in `config.json` beside the record on the server.

| Setting | Starts at | What it does |
|---|---|---|
| `stop` | false | ends research, the queue and rendering at once |
| `auto_decide` | true | lets a settled experiment change how videos are made |
| `production.on` | true | the queue and rendering |
| `production.max_videos_per_day` | 4 | a ceiling, not a target: nothing under `min_score` is made to reach it |
| `production.max_spend_per_day` | 1.00 | dollars of voice, estimated |
| `production.max_spend_per_month` | 15.00 | |
| `production.voice_dollars_per_1000_chars` | 0.30 | the estimate the ledger uses; set it to what the voice plan charges |
| `production.voice_providers` | eleven | a machine set to another voice does not render |
| `production.render_hours` | 8, 23 | my machine's own clock |
| `production.min_score` | 0.55 | nothing ranked lower is queued |
| `production.formats` | eleven, no `miss` | a video that only announces a miss is not made; misses stay on the site, in the receipt and in the weekly recap |
| `production.experiment_share` | 0.5 | how much of a day may try a version that is not today's way |
| `research.on` | true | |
| `research.daily_model` | haiku | Reads the morning's counts, and reads each page in the weekly reading |
| `research.weekly_model` | haiku | Weighs the checked findings, one call a week. Raise it if the choosing is poor; the reading itself stays cheap |
| `research.weekly_sources` | 10 | Pages fetched and read in one weekly run |
| `research.max_spend_per_day`, `..._per_month` | 1.00, 8.00 | |

## The record is the server's

`python scripts/marketing_intel.py push` sends what the server does not have
yet: videos made since the last send, new findings, and readings taken since
then, two hundred at a time. `push --all` sends everything, for the first time
or to put the two back in step, and prints the counts on both sides.

Running `collect` by hand only syncs. Rendering is started by the scheduled
task, or by name with `python scripts/marketing_produce.py work`, and by
nothing else.

Nothing sent can overwrite what the server has. A reading, a post or a
decision the server already holds is left exactly as it is. A video replaces
the server's copy only when it has been rendered again since. Sending twice
adds nothing.

## Whether it learns

The loop is: the plan chooses a subject, the queue gives it a version, my
machine makes it, I post it, the server reads its numbers at fixed ages, the
experiment is read at a day old, and `adapt` changes the default only when
every version has 16 posts, 600 people reached, four different days, and an
interval on the difference that excludes zero. The change is written down with
the numbers it was made on, what could still be wrong with them, and how to
undo it, and the next experiment in line opens.

That whole path is run in the self-test on made-up posts, including the cases
where it must not change anything: too few posts, no clear gap, and
`auto_decide` off.

It has not happened for real, and will not for months at this size. Sixteen
posts a version at about fifteen people a reel is not 600 people. Until then
the defaults stand, which is what should happen.

## What has been tested, and how

`python scripts/marketing_intel.py selftest` runs all of it on a throwaway
record, on the server's Python as well as mine. Beyond that:

- The hourly run in a Linux container on a copy of the real record: a clean
  run, two runs at once (the second leaves), and a run killed part way (the
  next one carries on).
- Every route, with the real record's history moved into an empty one: counts
  match, a second send adds nothing, an older copy does not overwrite.
- A dead token and a missing token: the job fails by name, the rest runs, and
  the note appears in the outbox.
- A backup opened again and counted.

Not tested, because they need the server itself: the systemd timer firing, a
restart of the real API container, and the two research jobs against the live
API.

## What is not built

- **Rendering on the server.** See above for why. The queue is the substitute.
- **Reading other accounts' posts directly.** Instagram gives no compliant way
  to. The weekly reading works from what is published about them.
- **The three lift rules in the replay itself.** `/record/replay` names them
  as not applied. `lab/training/research_replay_rules.py` measures what two of
  them would add, read-only. The third cannot be replayed.
- **A model update video that writes itself.** `--card update --say "..."`
  makes one; what changed in the model is mine to say.
- **Profile visits and the retention curve per reel.** Instagram does not
  give them through the API.

## The story video (proof of concept, 6 December 2026)

`scripts/build_reel.py` tells one pick as a story of about thirty seconds, beside
`build_video.py`, which is untouched and still makes everything the queue asks for.
One structure so far, "bait": the case against the pick first, then how often he
has actually done it, our number, and what the price asks. It only fits a
touchdown-pass pick whose matchup argues against it, and it says so and stops
on anything else.

    python scripts/build_reel.py marketing/social/posts/<folder> --player "Sam Darnold" --draft
    python scripts/build_reel.py marketing/social/posts/<folder> --player "Sam Darnold"

`--draft` is silent and free. The voiced one is a single ElevenLabs take, checked
against the day's voice limit and charged to the ledger before the call. The take
is kept in `marketing/.cache/takes`, so drawing the same words again is free.
Gaps in the voice longer than a third of a second are cut down to that.

What it decided is written to the asset's `variants` and to a `.json` beside the
video: structure, hook, words a minute, scenes, frames a second, caption style,
transitions, voice settings, outro length, and a check of the sound (peak,
clipping, longest quiet stretch, range). Nothing reads those yet.

### What a video says and what it leaves to the site

Decided 9 December 2026. A video is there to bring people to the site, and the
site and the research are where the record is judged. So a video says the pick,
the case for it, our number, the line, and for a graded pick what happened. It
does not say the price, what the price needs, expected value, the tier, or how
earlier picks on that player went. Prices move after a video is made, which is
one more reason to leave them out. `--price` and `--honest` put those lines back
for a video that is meant to teach them.

What this does not change: nothing false, no guarantee, no single result offered
as the record, and any hit rate that is quoted still comes with its count and
what the prices needed. The price, book, tier, chance and the time they were read
are stored with every video in `facts`, so the research loses nothing.

A graded pick (`--called rec_yds:1325`) and a pick in any market straight off the
board are both told now. The opening is whichever the numbers hold: his last
games running against the pick, the matchup running against it, how seldom he
has done it, or, for a graded pick, what he had been doing before we went the
other way.

### In the queue, and what lands in Drive

From 9 December the queue makes a `pick` and a `called` video with
`build_reel.py`. Every other format still comes from `build_video.py`. Nothing
else about the queue changed: the server fills it, my machine's hourly task
renders between the render hours, each video is checked, and it is copied to the
Drive outbox. Posting is by hand.

Each story video lands with two captions of its own: `<video>-caption.txt` for
Instagram and `<video>-x-caption.txt` for X, which is kept to 280 characters. Both
carry the notice and tags: the player, both teams, #NFLProps, #PlayerProps, #NFL
and the night (#TNF, #MNF). On X the tags are dropped from the end until it fits.

A take that is already kept is free and is not weighed against the day's limit.

The outbox is laid out by day, from 9 December:

    PriorLine Outbox/2026-12-10/01 - Prediction Receipt - Smith Njigba/video.mp4
                                                                      /instagram-caption.txt
                                                                      /x-caption.txt
                               /02 - Upcoming Projection - .../
                               /DAILY-BRIEF.md

The day is the day the post was built. The number is the order it arrived and
does not change. `DAILY-BRIEF.md` is written again each time something lands:
what is there, the order and time of day to post it, why each was made (from the
plan's own reasons), anything held back, what the voice cost on this machine, and
which experiments are open. A link in an X caption is tagged `?utm_source=x`, so
visits from X are counted apart from Instagram's.

The voice is counted in two ledgers and once in each: the server's, from the
characters my machine reports when a queued job ends, which is what the queue is
held to; and my machine's own, which the story video charges before it calls the
voice. Neither is sent to the other. The server's figure leaves out the few
dozen characters of direction the story video adds, about two cents a video.

Not built: X posts of their own kind (threads, graphics made for X), reading X's
numbers, a plan made the night before for the next day, and a queued job seen
through the new renderer from the server to a published post.

### The day before

The rule from 13 December: a day's posts are in Drive by noon the day before,
every day, named for the day and the player.

`scripts/marketing_daybefore.py` runs on the server every hour at forty past,
from `priorline-posts.timer` through `deploy/run_posts.sh`, and makes whatever
tomorrow and the day after are still missing. The day after is made early on
purpose, so an hour or a morning that fails costs nothing. It runs in a small
image of its own (`deploy/posts.Dockerfile`), reads the board through the
public API, and puts the finished posts in Google Drive with rclone. A day gets:

1. a card of up to five picks, when that day has games
2. two story videos of picks from that day's games, or from the next games
   when the day has none, never a player who had a video that week
3. a video of a pick that came in: one when there are picks, two when not

It needs, once: an rclone remote named `gdrive` in
`/etc/priorline/rclone/rclone.conf`, `ELEVENLABS_API_KEY` in
`/etc/priorline/env`, and the fonts and the beat in Drive under
`PriorLine Outbox/_server`, which are not in the repository. It was rehearsed
in that image on my own machine; the Drive step was not.

It never makes a video of a pick that lost, and nothing here sells honesty.
The site holds the whole record.

In Drive: `PriorLine Outbox / December 14 / December 14, Matthew Stafford (video)`,
with `video.mp4`, an `Instagram` folder and an `X` folder in each, and `POST THESE.txt` for
the day. `--day 2026-12-14` makes one day, `--dry` says what it would make.
What it did is in `/var/log/priorline/posts.log`.

The hourly queue no longer renders: it made a day's videos on that day, too
late to post. It still collects the numbers. `QUEUE_RENDERS=1` turns it back on.

### How it opens

The voice is ElevenLabs' `eleven_v3` at its loosest setting, with a direction for
each beat (`DIRECT`), and my beat starts at its drop (`music_start` in
`marketing/.cache/produce.json`). I settled on both on 6 December; do not change
them without asking me.

`hooks()` writes every way the story could open, seven so far, each a different
idea of why somebody would stay (something does not add up, see these first, on
paper, the model disagrees, the matchup alone, the count first, right player
wrong price). Each carries its own first picture: his face and name from the
first frame, a plate, and a second plate that lands on a word of the hook. One is
dropped if the numbers do not support it, if it opens on filler, or if it takes
over nine seconds to say. `pick_hook()` takes the best rated and marks one down a
point and a half for each of the last three reels that opened the same way.
`--hook "on paper"` forces one.

The ratings are mine, given before anything was posted. They are a judgment and
not a measure. The hook's kind is stored as the asset's `hook` arm, its wording as
the asset's `hook`, and every candidate with its score in `variants`, so the
record can say which kinds held people once reels are posted. Nothing feeds that
back into the ratings yet, and with no posted reel there is nothing to feed.

What it copies from the Elite Picks advertisement is a guess about what holds
attention, not a finding. One video exists. Nothing has been posted or measured.
