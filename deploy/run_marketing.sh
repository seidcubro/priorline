#!/bin/sh
# One marketing hour, inside the API container, which already has the record
# and the code mounted and the tokens in its environment.
#
#   sh deploy/run_marketing.sh            whatever is due
#   sh deploy/run_marketing.sh --all      everything, now
#   sh deploy/run_marketing.sh --status   what ran and how it went
#
# The lock stops two of these overlapping. -n means the second one leaves at
# once instead of queueing, and that is reported as a skip, not a failure.
set -e
cd "${REPO:-/opt/priorline}"
LOCK="${MARKETING_LOCK:-/var/lock/priorline-marketing.lock}"
BUSY=75

# The work runs inside the API container. If that is down, this has nothing to
# run in, and the API's own health check is what should say so: without this
# an outage paged once for the API and then again every hour from here.
if ! docker compose -f deploy/docker-compose.prod.yml ps --status running --services 2>/dev/null \
     | grep -qx api; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] marketing skipped: the api container is not running"
    exit 0
fi

set +e
/usr/bin/flock -n -E "$BUSY" "$LOCK" \
    docker compose -f deploy/docker-compose.prod.yml exec -T api \
    python /opt/scripts/marketing_run.py "$@"
status=$?
set -e

if [ "$status" = "$BUSY" ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] marketing skipped: the last run is still going"
    exit 0
fi
exit "$status"
