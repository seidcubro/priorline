#!/bin/sh
# Make the posts for tomorrow and the day after, and put them in Google Drive.
# The rule: a day's posts are in Drive by noon the day before, every day. This
# runs every hour from priorline-posts.timer and makes whatever is missing, so
# an hour that fails is made up by the next.
#
#   sh deploy/run_posts.sh                    what is missing
#   sh deploy/run_posts.sh --day 2026-12-14   one day
#   sh deploy/run_posts.sh --dry              say what it would make
#
# Needs, once: /etc/priorline/rclone/rclone.conf with a remote named gdrive,
# and ELEVENLABS_API_KEY in /etc/priorline/env. See docs/MARKETING.md.
set -e
cd "${REPO:-/opt/priorline}"
DRIVE="${POSTS_DRIVE:-gdrive:PriorLine Outbox}"
LOCK="${POSTS_LOCK:-/var/lock/priorline-posts.lock}"
BUSY=75

docker build -q -t priorline-posts -f deploy/posts.Dockerfile deploy >/dev/null

set +e
/usr/bin/flock -n -E "$BUSY" "$LOCK" \
    docker run --rm -v "$PWD":/opt/priorline -v /etc/priorline/rclone:/rclone \
    -e ELEVENLABS_API_KEY -e PRIORLINE_OUTBOX=/opt/priorline/marketing/outbox -e DRIVE="$DRIVE" \
    priorline-posts sh -c '
        set -e
        R="rclone --config /rclone/rclone.conf"
        # The fonts and the beat are not in the repository. They are kept in Drive.
        $R copy "$DRIVE/_server/fonts" marketing/fonts
        $R copy "$DRIVE/_server/beat.mp3" marketing/.cache
        [ -f marketing/.cache/produce.json ] || echo "{\"engine\": \"eleven\", \"music\": \"/opt/priorline/marketing/.cache/beat.mp3\", \"music_start\": 19.5}" > marketing/.cache/produce.json
        python scripts/marketing_daybefore.py "$@"
        $R copy marketing/outbox "$DRIVE"
        # A video is 70 MB. What is in Drive stays there; the copies here go after eight days.
        find marketing/outbox marketing/social/posts -name "*.mp4" -mtime +8 -delete
    ' posts "$@"
status=$?
set -e
if [ "$status" = "$BUSY" ]; then
    echo "[$(date "+%Y-%m-%d %H:%M:%S")] posts skipped: the last run is still going"
    exit 0
fi
exit "$status"
