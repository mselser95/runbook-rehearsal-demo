#!/usr/bin/env bash
# Removes everything run-demo.sh creates. Safe to run more than once, and safe
# on a machine that never ran the demo.
#
# It removes THREE CONTAINERS AND ONE NETWORK, BY NAME. Never `docker rm -f
# $(docker ps -aq)`, never `docker network prune`, never `docker system prune`:
# this daemon is shared with unrelated stacks and those commands would be a
# worse outage than anything they were cleaning up. Nothing here reads, lists
# for deletion, or touches anything that is not `rbr-` prefixed.
#
# It reports what it ACTUALLY removed, checking first rather than trusting an
# exit code -- `docker rm -f` on a container that was never there exits
# non-zero, and `docker network rm` on a missing network exits non-zero too, so
# a teardown built on exit codes reports failures for work it never had to do
# and successes it never verified. The last lines are a COUNT of survivors, and
# that count is the evidence.
#
# RBR_PLANT=1 plants a stray container before counting. That is this file's own
# non-vacuity check: a teardown whose count has only ever been observed at zero
# has not been observed.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

NET=rbr-net
CONTAINERS=(rbr-redis rbr-worker rbr-producer)
PORTS=(7931 7932)
# Pinned, and the same digest run-demo.sh uses: the plant must not pull a
# different image, and `docker create` on a tag would.
PY_IMAGE='python:3.12.9-slim-bookworm@sha256:48a11b7ba705fd53bf15248d1f94d36c39549903c5d59edcfa2f3f84126e7b44'

if [ "${RBR_PLANT:-0}" = "1" ]; then
  docker create --name rbr-stray-planted "$PY_IMAGE" sleep 1 >/dev/null 2>&1 \
    && echo "PLANTED a stray container rbr-stray-planted (RBR_PLANT=1)" \
    || echo "PLANT FAILED -- the mutation test below proves nothing"
fi

# --- the containers -----------------------------------------------------------
# The listing is CAPTURED and then matched, never `docker ps -a | grep -q name`.
# `grep -q` exits at its first match, the producer upstream takes SIGPIPE and
# dies 141, and under `set -o pipefail` the pipeline reports 141 -- which an
# `if` reads as "not found". The check would fail exactly on the runs where the
# container WAS there, and skip the removal.
NAMES="$(docker ps -a --format '{{.Names}}' 2>/dev/null || true)"
for c in "${CONTAINERS[@]}"; do
  if [ "$(printf '%s\n' "$NAMES" | grep -cx "$c" || true)" -gt 0 ]; then
    docker rm -f "$c" >/dev/null 2>&1
    echo "container ${c}: removed"
  else
    echo "container ${c}: not present"
  fi
done

# --- the network --------------------------------------------------------------
# Only rbr-net. The default `bridge` network and any network another stack made
# are not this script's business.
NETS="$(docker network ls --format '{{.Name}}' 2>/dev/null || true)"
if [ "$(printf '%s\n' "$NETS" | grep -cx "$NET" || true)" -gt 0 ]; then
  docker network rm "$NET" >/dev/null 2>&1 \
    && echo "network ${NET}: removed" \
    || echo "network ${NET}: could NOT be removed (something is still attached)"
else
  echo "network ${NET}: not present"
fi

# --- the scratch directory ----------------------------------------------------
# `/bin/rm -r` on a specific path, never `rm -rf` on a variable that could be
# empty.
if [ -d "${HERE}/work" ]; then
  /bin/rm -r "${HERE}/work"
  echo "scratch work dir: removed"
else
  echo "scratch work dir: not present"
fi

# --- COUNT the survivors ------------------------------------------------------
# Counted rather than inferred from the exit codes above. Every `|| true` is
# required and not cosmetic: `grep -c` exits 1 when it selects no lines, which
# HERE is the success case, and under a stricter shell that would abort the
# teardown exactly when it had worked perfectly.
#
# The container count uses the `rbr-` PREFIX rather than the three names above,
# so a container this demo did not know it made -- or a stray planted by
# RBR_PLANT=1 -- is still counted. Counting only what you removed is how a
# teardown reports zero survivors while one is running.
LEFT_C="$(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -c '^rbr-' || true)"
LEFT_N="$(docker network ls --format '{{.Name}}' 2>/dev/null | grep -c '^rbr-' || true)"
LEFT_V="$(docker volume ls --format '{{.Name}}' 2>/dev/null | grep -c '^rbr-' || true)"
LEFT_W=0; [ -d "${HERE}/work" ] && LEFT_W=1
LEFT_P=0
for p in "${PORTS[@]}"; do
  n="$(lsof -nP -iTCP:"$p" -sTCP:LISTEN 2>/dev/null | grep -c LISTEN || true)"
  LEFT_P=$(( LEFT_P + ${n:-0} ))
done
OTHER_C="$(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -vc '^rbr-' || true)"

echo "remaining rbr-* containers: ${LEFT_C}   rbr-* networks: ${LEFT_N}   rbr-* volumes: ${LEFT_V}   work dirs: ${LEFT_W}   listeners on 7931-7932: ${LEFT_P}"
echo "other containers on this daemon, untouched: ${OTHER_C:-0}"
if [ "${LEFT_C:-0}" -ne 0 ] || [ "${LEFT_N:-0}" -ne 0 ] || [ "${LEFT_V:-0}" -ne 0 ] \
   || [ "${LEFT_W:-0}" -ne 0 ] || [ "${LEFT_P:-0}" -ne 0 ]; then
  echo "teardown INCOMPLETE" >&2
  exit 1
fi
echo "done"
