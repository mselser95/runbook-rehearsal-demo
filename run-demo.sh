#!/usr/bin/env bash
# A runbook is a CLAIM that a procedure works, and it decays silently. The
# command changes, the flag is renamed, the container gets a new name, the
# service is gone -- and none of that produces a failing build, a red check, or
# a notification. It produces a document that is still perfectly readable and no
# longer true, and the first person to find out is whoever is holding the pager
# at 3am, which is the person least able to fix it.
#
# `tier-policy.yaml` says `runbooks: {required: true, exercise_cadence:
# quarterly}` and nothing in this framework exercises anything.
#
# This demo makes that executable, in about five minutes, on docker alone. A
# queue, a consumer with a real failure mode, and a runbook written as EXECUTABLE
# steps -- each a command plus an assertion of what the system must look like
# afterwards. A rehearsal harness induces the failure, runs the runbook step by
# step, asserts each postcondition, and reports which steps worked, which are
# stale, and how old the last successful rehearsal was. Then a flag the runbook
# uses is RENAMED, and the rehearsal catches it, names the step, and prints the
# exact command that no longer works.
#
#   ./run-demo.sh                                  the validated run; exits 0
#   RBR_CONTROL=no-breakage        ./run-demo.sh   exits 1 (the self-check)
#   RBR_CONTROL=no-postconditions  ./run-demo.sh   exits 1 (THE central one)
#   RBR_CONTROL=dead-citation      ./run-demo.sh   exits 1 (§10's own question)
#   RBR_CONTROL=self-healing       ./run-demo.sh   exits 1 (PROMOTED -- below)
#   RBR_CONTROL=stale-record       ./run-demo.sh   exits 1 (fresh, wrong subject)
#   RBR_CONTROL=decay-undetected   ./run-demo.sh   exits 1 (the success assertion)
#   ./teardown.sh                                  removes everything and COUNTS
#
# THE PROMOTED CONTROL was not designed; it is the answer to "what would still
# pass if every assertion I wrote held?". Every step can reach its postcondition
# while the runbook does NOTHING -- if the failure heals on its own during the
# minute it takes to read the procedure. The rehearsal would then be a
# measurement of time passing, credited to a document. So the validated run
# carries a NULL ARM: the same induced failure, the same elapsed wall-clock, no
# procedure at all, and the observation that the system is still broken. The
# `self-healing` control turns on the consumer's poison timeout and shows the
# whole rehearsal passing while proving nothing.
#
# Everything is `rbr-` prefixed: the containers rbr-redis / rbr-worker /
# rbr-producer, the network rbr-net, the scratch directory work/. Published
# ports are 7931-7932, on 127.0.0.1 only. Nothing that is not `rbr-` prefixed is
# read, listed for deletion, or touched.
#
# Sources, cited honestly -- there is no academic result behind this one:
#   Beyer, Jones, Petoff & Murphy (eds.), "Site Reliability Engineering"
#   (O'Reilly, 2016), on operational documentation and on-call; and this
#   framework's own dimensions.md §10, whose Row line already asks whether
#   runbook citations RESOLVE and whether runbooks are "tested or stale".
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${HERE}/work"
cd "$HERE"

# --- pins ---------------------------------------------------------------------
# BY DIGEST. tier-policy.yaml's dependency_currency.gate_tooling_pinned:
# immutable_identifier says a tag is not a pin. The reason bites here: every
# timing below is a measurement of one redis and one python under one kernel,
# and a tag that moves turns a measurement into folklore. Resolved 2026-08-28
# with `docker buildx imagetools inspect`; both are multi-arch INDEX digests, so
# they resolve per architecture and this file reads the same on amd64.
REDIS_IMAGE='redis:7.4.2@sha256:fbdbaea47b9ae4ecc2082ecdb4e1cea81e32176ffb1dcf643d422ad07427e5d9'
PY_IMAGE='python:3.12.9-slim-bookworm@sha256:48a11b7ba705fd53bf15248d1f94d36c39549903c5d59edcfa2f3f84126e7b44'

# --- names and ports (rbr- prefix, 793x) --------------------------------------
NET=rbr-net
C_REDIS=rbr-redis
C_WORKER=rbr-worker
C_PROD=rbr-producer
PORT_REDIS=7931
PORT_METRICS=7932

RUNBOOK="${HERE}/runbook/queue-wedged.yaml"
PROSE="${HERE}/runbook/queue-wedged-prose.yaml"
POLICY="${HOME}/dev/personal/production-skills/_shared/tier-policy.yaml"
DIMS="${HOME}/dev/personal/production-skills/_shared/dimensions.md"
PROBE="${HOME}/dev/personal/production-skills/_shared/probes/verify-standard.sh"

NULL_ARM_S=60          # the control arm; must outlast the procedure's recovery
CADENCE_DAYS=92        # `exercise_cadence: quarterly`

CONTROL="${RBR_CONTROL:-}"
case "$CONTROL" in
  ''|no-breakage|no-postconditions|dead-citation|self-healing|stale-record|decay-undetected) ;;
  *) echo "unknown RBR_CONTROL='${CONTROL}' (expected: no-breakage | no-postconditions | dead-citation | self-healing | stale-record | decay-undetected)" >&2; exit 2 ;;
esac

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
note() { printf '   %s\n' "$*"; }
fail() { printf '\n\033[1;31m!! %s\033[0m\n' "$*" >&2; exit 1; }

# grep's "no match => exit 1" is the PASSING case for several checks below, and
# under `set -e` a bare grep would kill the run exactly when nothing was wrong.
count_out() { local n; n="$(grep -c -- "$2" <<<"$1" || true)"; printf '%s' "${n:-0}"; }
countf()    { local n; n="$(grep -cF -- "$2" "$1" 2>/dev/null || true)"; printf '%s' "${n:-0}"; }

obs()  { python3 "${HERE}/scripts/observe.py" --what snapshot; }
jqf()  { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$@"; }
rq()   { python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); exec("print("+sys.argv[2]+")")' "$@"; }

# EMPTY GITIGNORED DIRECTORIES DO NOT SURVIVE A CLONE. git cannot track one, so
# a fresh clone has no work/, and the first `> work/anything` fails with an
# error about the FILE rather than about the directory. mkdir -p, always, before
# any redirect.
mkdir -p "$WORK" "${WORK}/app" "${WORK}/decayed-docs/runbook"

# =============================================================================
say "1/13  Preflight: tools, pins, ports, and a clean slate that is only OURS"
for t in docker python3 curl shasum awk sed grep lsof; do
  command -v "$t" >/dev/null || fail "$t is required"
done
python3 -c 'import yaml' 2>/dev/null \
  || fail "python3 needs PyYAML (the runbook is YAML and every script here parses it)"
note "docker  : $(docker version --format '{{.Server.Version}}')"
note "python3 : $(python3 -VV | head -1)"
note "redis   : ${REDIS_IMAGE%%@*}   ${REDIS_IMAGE#*@}"
note "python  : ${PY_IMAGE%%@*}   ${PY_IMAGE#*@}"

for p in "$PORT_REDIS" "$PORT_METRICS"; do
  n="$(lsof -nP -iTCP:"$p" -sTCP:LISTEN 2>/dev/null | grep -c LISTEN || true)"
  [ "${n:-0}" -eq 0 ] || fail "port ${p} is in use. Preflight refuses to bind whatever is free: a port that silently moved would make every 'the service published this' claim below a claim about something else."
done
ALL_C="$(docker ps -a --format '{{.Names}}' 2>/dev/null || true)"
OURS="$(count_out "$ALL_C" '^rbr-')"
OTHERS=$(( $(printf '%s\n' "$ALL_C" | grep -c . || true) - OURS ))
[ "$OURS" -eq 0 ] || fail "${OURS} rbr-* container(s) already exist. Run ./teardown.sh: adopting a leftover would make this run a report about code that is not in this repo."
# The NETWORK too, and it was missing from the first version of this preflight:
# `docker network create … || true` below would silently adopt a leftover
# rbr-net from an aborted run. teardown.sh already COUNTS rbr-* networks, so the
# asymmetry was visible in this repo's own teardown output and nowhere else --
# a resource the cleanup knows about and the setup does not.
OURN="$(count_out "$(docker network ls --format '{{.Name}}' 2>/dev/null || true)" "^${NET}\$")"
[ "${OURN:-0}" -eq 0 ] || fail "the docker network ${NET} already exists. Run ./teardown.sh rather than letting this run adopt it: a network from an aborted run may have containers still attached that this preflight cannot see."
note "ports ${PORT_REDIS}-${PORT_METRICS} free; 0 rbr-* containers and 0 rbr-* networks present; ${OTHERS} other container(s) on this daemon, none of them touched"

if [ -n "$CONTROL" ]; then
  printf '\n\033[1;33m   RBR_CONTROL=%s -- this is a NEGATIVE run and is expected to exit non-zero.\033[0m\n' "$CONTROL"
fi

# =============================================================================
say "2/13  The service, and a CALIBRATION of the observer on a healthy system"
docker network create "$NET" >/dev/null 2>&1 || true
cp "${HERE}/service/"*.py "${WORK}/app/"

POISON_TIMEOUT=0
[ "$CONTROL" = "self-healing" ] && POISON_TIMEOUT=25

docker run -d --name "$C_REDIS" --network "$NET" \
  -p "127.0.0.1:${PORT_REDIS}:6379" "$REDIS_IMAGE" \
  redis-server --save '' --appendonly no >/dev/null
docker run -d --name "$C_WORKER" --network "$NET" \
  -p "127.0.0.1:${PORT_METRICS}:7932" \
  -v "${WORK}/app:/app:ro" \
  -e RBR_REDIS_HOST="$C_REDIS" -e RBR_POISON_TIMEOUT="$POISON_TIMEOUT" \
  "$PY_IMAGE" python3 /app/worker.py >/dev/null
docker run -d --name "$C_PROD" --network "$NET" \
  -v "${WORK}/app:/app:ro" -e RBR_REDIS_HOST="$C_REDIS" \
  "$PY_IMAGE" python3 /app/producer.py >/dev/null
note "3 containers on network ${NET}; poison timeout = ${POISON_TIMEOUT}s"

READY=0
for _ in $(seq 1 60); do
  if obs > "${WORK}/boot.json" 2>/dev/null; then
    if [ "$(rq "${WORK}/boot.json" 'd["store_reachable"] and d["metrics_reachable"]')" = "True" ]; then
      READY=1; break
    fi
  fi
  sleep 1
done
[ "$READY" -eq 1 ] || fail "the service never came up; nothing below would be about a running system"

# The observer, on a KNOWN-GOOD case, before it is pointed at anything. A "no
# findings" from a detector that has never been shown to find anything is
# silence, not evidence.
python3 "${HERE}/scripts/observe.py" --what trend --seconds 6 > "${WORK}/healthy.json"
H_PROC="$(rq "${WORK}/healthy.json" 'd["processed_delta"]')"
H_HB="$(rq "${WORK}/healthy.json" 'd["heartbeat_age"]')"
H_Q="$(rq "${WORK}/healthy.json" 'd["queue"]')"
H_SERIES="$(rq "${WORK}/healthy.json" 'len(d["metrics_series"])')"
note "healthy baseline over 6s: processed_delta=${H_PROC} (>0)   heartbeat_age=${H_HB}s (<3)   queue=${H_Q}   series published=${H_SERIES}"
python3 - "$H_PROC" "$H_HB" <<'PY' || fail "the observer cannot see a HEALTHY system as healthy. Every judgement below would be a judgement made by an instrument that was never calibrated."
import sys
proc, hb = float(sys.argv[1]), float(sys.argv[2])
sys.exit(0 if proc > 0 and hb < 3 else 1)
PY
note "the observer distinguishes a working consumer from a wedged one in the direction where the answer is already known"

# =============================================================================
say "3/13  What the policy asks for, and what checks it today"
# The three framework files this step measures. They are a HARD requirement and
# not an optional enrichment: step 3 is the demo's claim that a policy key is
# enforced by nothing, and a run that could not read the policy has no business
# making it. A "skipped, framework not found" line here would be the exact shape
# this repository exists to name -- a check that reports green when it did not
# run. If you are reading this on a machine without production-skills checked
# out, clone it beside this repo (see the README's prerequisites).
for f in "$POLICY" "$DIMS" "$PROBE"; do
  [ -f "$f" ] || fail "missing ${f}. Step 3/13 MEASURES the gap this demo cashes -- which rows the standard probe emits and which words never appear in it -- and it is not skippable: a run that could not read the policy cannot claim the policy is unenforced. Clone github.com/<your org>/production-skills so that ${POLICY%/*} exists, or delete this step and the README's gap section with it."
done
POL_LINE="$(grep -nE 'runbooks: \{ *required' "$POLICY" || true)"
[ -n "$POL_LINE" ] || fail "tier-policy.yaml no longer contains the runbooks key this demo cashes"
note "tier-policy.yaml:${POL_LINE}"
DIM_LINE="$(grep -n 'runbooks tested or stale' "$DIMS" || true)"
[ -n "$DIM_LINE" ] || fail "dimensions.md no longer carries the §10 Row line this demo cashes; the claim in the README would be about a file that has moved on"
note "dimensions.md:${DIM_LINE}"
PROBE_SHA="$(shasum -a 256 "$PROBE" | awk '{print $1}')"
ROWS="$(grep -oE 'row "[a-z0-9:_.-]+"' "$PROBE" | sort -u | grep -c . || true)"
N_CIT="$(countf "$PROBE" 'runbook-citations-resolve')"
N_REH="$(grep -ci 'rehears' "$PROBE" || true)"
N_CAD="$(grep -ci 'exercise_cadence' "$PROBE" || true)"
note "verify-standard.sh sha256 ${PROBE_SHA}"
note "  ${ROWS} distinct rows; 'runbook-citations-resolve' appears ${N_CIT} times -- HALF the §10 Row question IS checked"
note "  grep -ci rehears        -> ${N_REH}"
note "  grep -ci exercise_cadence -> ${N_CAD}"
if [ "${N_REH:-0}" -eq 0 ] && [ "${N_CAD:-0}" -eq 0 ]; then
  note "  so: the citations half of §10's Row line is enforced, and the EXERCISE half is enforced by nothing"
else
  note "  (a probe row for rehearsal now exists; this demo's gap claim is STALE and the README must be corrected)"
fi

# =============================================================================
say "4/13  CALIBRATION: the verdict classifier on cases whose answers are known"
python3 "${HERE}/scripts/classify.py" --calibrate "${HERE}"/fixtures/obs-*.json \
  || fail "the classifier disagrees with a known case; a later verdict from it would be an opinion"
set +e
python3 "${HERE}/scripts/classify.py" --calibrate >/dev/null 2>&1
EMPTY_RC=$?
set -e
[ "$EMPTY_RC" -eq 2 ] || fail "zero-inputs and zero-findings share an exit code (${EMPTY_RC}); a broken glob would then be a green rehearsal"
note "zero cases exits ${EMPTY_RC}, not 0 -- 'checked nothing' and 'found nothing' are different answers"

# =============================================================================
say "5/13  The runbook, and whether its citations RESOLVE"
RB_SHA="$(shasum -a 256 "$RUNBOOK" | awk '{print $1}')"
N_STEPS="$(python3 -c 'import yaml,sys; print(len(yaml.safe_load(open(sys.argv[1]))["steps"]))' "$RUNBOOK")"
N_POST="$(python3 -c 'import yaml,sys; print(sum(1 for s in yaml.safe_load(open(sys.argv[1]))["steps"] if (s.get("postcondition") or {}).get("expect")))' "$RUNBOOK")"
note "runbook/queue-wedged.yaml  sha256 ${RB_SHA}"
note "${N_STEPS} steps, ${N_POST} of them with a postcondition -- the part that makes a rehearsal able to fail"

DOC_ROOT="$HERE"
if [ "$CONTROL" = "dead-citation" ]; then
  # DECAY THE TARGETS, not the runbook. A doc anchor tidied away in an unrelated
  # PR, and a metric series the service stopped publishing. Both are real edits;
  # neither touches the runbook, and neither produces any other signal.
  sed 's/<a id="who-to-page"><\/a>//' "${HERE}/runbook/references.md" \
    > "${WORK}/decayed-docs/runbook/references.md"
  sed '/rbr_deadletter_depth %d/d; /HELP rbr_deadletter_depth/d' "${HERE}/service/worker.py" \
    > "${WORK}/app/worker.py"
  docker restart --timeout 5 "$C_WORKER" >/dev/null
  # `if ...; then break; fi` rather than `obs && break`, and the reason is NOT
  # the one an earlier version of this comment gave. It claimed `A && B` aborts
  # under `set -e` when A fails. MEASURED on bash 5.3.15, that is FALSE: errexit
  # exempts every command in an && list except the one after the final `&&`, so
  # `false && break` inside a loop is harmless and the loop runs to completion.
  # The real hazard of the form is different and narrower: an `A && B` that is
  # the LAST command of a script or function silently makes it exit 1 when A is
  # false. The `if` form is kept because it is clearer, not because the other
  # one is broken -- and the wrong justification is recorded here rather than
  # quietly deleted, since a confident comment that does not survive being run
  # is precisely this repository's subject.
  for _ in $(seq 1 40); do if obs >/dev/null 2>&1; then break; fi; sleep 1; done
  DOC_ROOT="${WORK}/decayed-docs"
  note "RBR_CONTROL=dead-citation: the #who-to-page anchor was removed from references.md and the consumer no longer publishes rbr_deadletter_depth"
fi

obs > "${WORK}/scrape.json"
python3 -c 'import json,sys
d=json.load(open(sys.argv[1]))
sys.stdout.write("\n".join(d["metrics_series"])+"\n")' "${WORK}/scrape.json" > "${WORK}/series.txt"
note "scraped $(grep -c . "${WORK}/series.txt" || true) series from the RUNNING service"

set +e
python3 "${HERE}/scripts/citations.py" --runbook "$RUNBOOK" --doc-root "$DOC_ROOT" \
  --series-file "${WORK}/series.txt" --json-out "${WORK}/citations.json"
CIT_RC=$?
set -e
if [ "$CONTROL" = "dead-citation" ]; then
  [ "$CIT_RC" -eq 1 ] || fail "two citation targets were deleted and the check reported ${CIT_RC}. dimensions.md §10's Row line asks exactly this question and nothing here can answer it."
  printf '\n\033[1;31m!! %s\033[0m\n' "RBR_CONTROL=dead-citation: $(rq "${WORK}/citations.json" 'd["dead"]') of $(rq "${WORK}/citations.json" 'd["checked"]') citations do not resolve. The runbook is unchanged and now points at a metric the service does not publish and an anchor that no longer exists. NOT PROVEN: that a runbook whose citations resolve is correct -- this control only shows the check is real." >&2
  exit 1
fi
[ "$CIT_RC" -eq 0 ] || fail "the runbook's citations do not resolve on the validated path"

# =============================================================================
say "6/13  Induce the failure -- and the SELF-CHECK that it took effect"
BEFORE="$(rq "${WORK}/scrape.json" 'd["processed"]')"
if [ "$CONTROL" = "no-breakage" ]; then
  POISON_OP=work
  note "RBR_CONTROL=no-breakage: injecting an ORDINARY job. Nothing will break, and the entire runbook below would still run to green."
else
  POISON_OP=stall
fi
PUSH_REPLY="$(docker exec "$C_REDIS" redis-cli LPUSH rbr:queue \
  "{\"id\":\"job-poison-1\",\"op\":\"${POISON_OP}\",\"ms\":20}")"
note "LPUSH returned ${PUSH_REPLY} -- that is the new list length. It is ACCEPTANCE of a submission and says NOTHING about the consumer having picked it up."

# Three independent direct observations, polled to a deadline.
SC_OK=0
for _ in $(seq 1 40); do
  python3 "${HERE}/scripts/observe.py" --what trend --seconds 4 > "${WORK}/induce.json"
  HB="$(rq "${WORK}/induce.json" 'd["heartbeat_age"]')"
  PD="$(rq "${WORK}/induce.json" 'd["processed_delta"]')"
  QD="$(rq "${WORK}/induce.json" 'd["queue_delta"]')"
  IF="$(rq "${WORK}/induce.json" 'd["inflight"]')"
  if python3 -c 'import sys
hb,pd,qd,inf=float(sys.argv[1]),float(sys.argv[2]),float(sys.argv[3]),float(sys.argv[4])
sys.exit(0 if hb>=8 and pd==0 and qd>0 and inf>=1 else 1)' "$HB" "$PD" "$QD" "$IF"; then
    SC_OK=1; break
  fi
done
note "heartbeat_age=${HB}s   processed_delta=${PD} over 4s   queue_delta=${QD}   inflight=${IF}"

cat > "${WORK}/selfcheck.json" <<JSON
{
  "confirmed": $( [ "$SC_OK" -eq 1 ] && echo true || echo false ),
  "method": "direct-observation",
  "submission_reply": "LPUSH -> ${PUSH_REPLY}",
  "observations": [
    {"name": "heartbeat frozen", "detail": "rbr_worker_heartbeat_seconds age ${HB}s"},
    {"name": "nothing completing", "detail": "rbr_jobs_processed_total delta ${PD} over 4s"},
    {"name": "backlog climbing", "detail": "rbr_queue_depth delta ${QD} over the same window"},
    {"name": "work claimed and uncompleted", "detail": "rbr_inflight_depth ${IF}"}
  ]
}
JSON

if [ "$CONTROL" = "no-breakage" ]; then
  [ "$SC_OK" -eq 0 ] || fail "the self-check CONFIRMED a failure on a run where an ordinary job was injected. The self-check is decoration and every control below rests on it."
  printf '\n\033[1;31m!! %s\033[0m\n' "RBR_CONTROL=no-breakage: the job was accepted (LPUSH -> ${PUSH_REPLY}) and the service never broke -- heartbeat_age=${HB}s, processed_delta=${PD}. Rehearsing the runbook from here would have run five commands against a healthy system and reported five green steps. NOT PROVEN: nothing. That is the point: a rehearsal without this check proves nothing and says it proved a runbook." >&2
  exit 1
fi
[ "$SC_OK" -eq 1 ] || fail "the induced failure was never confirmed to have taken effect within the deadline"
note "confirmed by 4 direct observations of the SERVICE, not by the exit code of the thing that submitted the fault"

# =============================================================================
say "7/13  The NULL ARM: the same failure, the same clock, no procedure at all"
note "waiting ${NULL_ARM_S}s and doing NOTHING. If the system recovers on its own, then every step of the runbook could 'succeed' and the rehearsal would be a measurement of time passing."
NA_START="$(date +%s)"
sleep "$NULL_ARM_S"
python3 "${HERE}/scripts/observe.py" --what trend --seconds 5 > "${WORK}/nullarm.json"
NA_DUR=$(( $(date +%s) - NA_START ))
NA_HB="$(rq "${WORK}/nullarm.json" 'd["heartbeat_age"]')"
NA_PD="$(rq "${WORK}/nullarm.json" 'd["processed_delta"]')"
NA_Q="$(rq "${WORK}/nullarm.json" 'd["queue"]')"
NA_REC=false
if python3 -c 'import sys
hb,pd=float(sys.argv[1]),float(sys.argv[2])
sys.exit(0 if (hb<6 and pd>0) else 1)' "$NA_HB" "$NA_PD"; then NA_REC=true; fi
note "after ${NA_DUR}s with no procedure: heartbeat_age=${NA_HB}s  processed_delta=${NA_PD}  queue=${NA_Q}  recovered_without_procedure=${NA_REC}"
cat > "${WORK}/nullarm-record.json" <<JSON
{
  "duration_s": ${NA_DUR},
  "recovered_without_procedure": ${NA_REC},
  "detail": "heartbeat_age ${NA_HB}s, processed_delta ${NA_PD} over 5s, queue ${NA_Q}"
}
JSON

if [ "$CONTROL" = "self-healing" ]; then
  [ "$NA_REC" = "true" ] || fail "the consumer was configured with a ${POISON_TIMEOUT}s poison timeout and the null arm did not observe it recovering. The control cannot demonstrate what it claims."
  printf '\n\033[1;31m!! %s\033[0m\n' "RBR_CONTROL=self-healing: the system recovered WITHOUT the procedure after ${NA_DUR}s (the consumer gives up on the poison job after ${POISON_TIMEOUT}s). Every step of the runbook would now have reached its postcondition -- and the runbook would have caused none of it. This is the answer to 'what would still pass if every assertion I wrote held?', and without the null arm nothing in this repository could tell the difference. NOT PROVEN: that the runbook works; that it does not; anything at all." >&2
  exit 1
fi
[ "$NA_REC" = "false" ] || fail "the system recovered without the procedure; whatever the rehearsal below reports would be unattributable"
note "still broken. Recovery after this point is attributable to the procedure and not to the clock."

# =============================================================================
say "8/13  REHEARSE the runbook, step by step, asserting each postcondition"
if [ "$CONTROL" = "no-postconditions" ]; then
  note "RBR_CONTROL=no-postconditions: rehearsing runbook/queue-wedged-prose.yaml -- the same five commands, no assertions. This is what a wiki page becomes when somebody scripts it."
  set +e
  python3 "${HERE}/scripts/rehearse.py" --runbook "$PROSE" --root "$HERE" \
    --out "${WORK}/rehearsal-naive.json" --tag naive --allow-no-postconditions
  NAIVE_RC=$?
  set -e
  # Poll: the naive runbook's last act is a restart, and the consumer re-wedges
  # a second or two later. Asserting "still broken" the instant the restart
  # returns would be asserting against the acceptance of the restart, which is
  # the very error this control is about.
  STILL_BROKEN=0
  for _ in $(seq 1 30); do
    python3 "${HERE}/scripts/observe.py" --what trend --seconds 6 > "${WORK}/after-naive.json"
    A_HB="$(rq "${WORK}/after-naive.json" 'd["heartbeat_age"]')"
    A_PD="$(rq "${WORK}/after-naive.json" 'd["processed_delta"]')"
    A_Q="$(rq "${WORK}/after-naive.json" 'd["queue"]')"
    if python3 -c 'import sys
hb,pd=float(sys.argv[1]),float(sys.argv[2])
sys.exit(0 if (hb>=8 and pd==0) else 1)' "$A_HB" "$A_PD"; then STILL_BROKEN=1; break; fi
  done
  note "the harness reported: $(rq "${WORK}/rehearsal-naive.json" 'd["outcome"]')  (exit ${NAIVE_RC})"
  note "the SERVICE, at that same moment: heartbeat_age=${A_HB}s  processed_delta=${A_PD} over 6s  queue=${A_Q}"
  [ "$NAIVE_RC" -eq 0 ] || fail "the naive rehearsal did NOT report success, so this control does not demonstrate the thing it exists to demonstrate"
  [ "$STILL_BROKEN" -eq 1 ] \
    || fail "the service recovered anyway, so 'green rehearsal, broken service' was not actually shown"
  printf '\n\033[1;31m!! %s\033[0m\n' "RBR_CONTROL=no-postconditions: five commands, five exit codes of 0, ALL-STEPS-PASSED -- and the consumer is still wedged (heartbeat_age=${A_HB}s, nothing processed in 6s, ${A_Q} jobs backed up). Every command in this runbook is CORRECT. The defect is that not one of them asserts anything about the system, and a step that cannot fail cannot pass either. NOT PROVEN: that the commands are wrong; they are not, and that is what makes this the shape that survives review." >&2
  exit 1
fi

set +e
python3 "${HERE}/scripts/rehearse.py" --runbook "$RUNBOOK" --root "$HERE" \
  --out "${WORK}/rehearsal-round1.json" --tag round1-current
R1_RC=$?
set -e
[ "$R1_RC" -eq 0 ] || fail "the runbook does not work against the failure it documents, before any decay was applied"
R1_TTR="$(rq "${WORK}/rehearsal-round1.json" 'd["time_to_recovery_s"]')"
note "recovery took ${R1_TTR}s, inside a null arm of ${NA_DUR}s that showed no recovery at all"
python3 "${HERE}/scripts/assemble-evidence.py" \
  --rehearsal "${WORK}/rehearsal-round1.json" --selfcheck "${WORK}/selfcheck.json" \
  --null-arm "${WORK}/nullarm-record.json" --out "${WORK}/evidence-round1.json" >/dev/null
note "evidence written: work/evidence-round1.json (rehearsal + self-check + null arm)"
note "last successful rehearsal of this runbook: $(rq "${WORK}/evidence-round1.json" 'd["completed_at"]')  (0 days ago; cadence allows ${CADENCE_DAYS})"

# =============================================================================
say "9/13  DECAY: rename a flag the runbook uses, and rehearse again"
note "renaming admin.py's --job-id to --job. One line, in the deployed copy under work/app/. Nothing else changes: not the runbook, not the service's behaviour, not a test, not a build."
sed -i.bak 's/^QUARANTINE_JOB_FLAG = "job-id"$/QUARANTINE_JOB_FLAG = "job"/' "${WORK}/app/admin.py"
/bin/rm "${WORK}/app/admin.py.bak"
CHANGED="$(countf "${WORK}/app/admin.py" 'QUARANTINE_JOB_FLAG = "job"')"
[ "${CHANGED:-0}" -eq 1 ] || fail "the rename did not apply; the decay below would be a decay of nothing"
note "deployed flags now: $(docker exec "$C_WORKER" python3 /app/admin.py flags quarantine | tr '\n' ' ')"

docker exec "$C_REDIS" redis-cli LPUSH rbr:queue \
  '{"id":"job-poison-2","op":"stall","ms":20}' >/dev/null
SC2_OK=0
for _ in $(seq 1 40); do
  python3 "${HERE}/scripts/observe.py" --what trend --seconds 4 > "${WORK}/induce2.json"
  HB2="$(rq "${WORK}/induce2.json" 'd["heartbeat_age"]')"
  PD2="$(rq "${WORK}/induce2.json" 'd["processed_delta"]')"
  QD2="$(rq "${WORK}/induce2.json" 'd["queue_delta"]')"
  IF2="$(rq "${WORK}/induce2.json" 'd["inflight"]')"
  if python3 -c 'import sys
hb,pd,qd,inf=float(sys.argv[1]),float(sys.argv[2]),float(sys.argv[3]),float(sys.argv[4])
sys.exit(0 if hb>=8 and pd==0 and qd>0 and inf>=1 else 1)' "$HB2" "$PD2" "$QD2" "$IF2"; then
    SC2_OK=1; break
  fi
done
[ "$SC2_OK" -eq 1 ] || fail "the second induced failure was never confirmed"
note "the same failure, confirmed again: heartbeat_age=${HB2}s  processed_delta=${PD2}  inflight=${IF2}"
cat > "${WORK}/selfcheck2.json" <<JSON
{
  "confirmed": true,
  "method": "direct-observation",
  "observations": [
    {"name": "heartbeat frozen", "detail": "age ${HB2}s"},
    {"name": "nothing completing", "detail": "processed delta ${PD2} over 4s"},
    {"name": "backlog climbing", "detail": "queue delta ${QD2}"}
  ]
}
JSON

set +e
if [ "$CONTROL" = "decay-undetected" ]; then
  note "RBR_CONTROL=decay-undetected: the classifier is replaced by 'exit code 0 means the step worked' (RBR_BLIND=1), which is what a rehearsal harness that trusts exit codes already is."
  RBR_BLIND=1 python3 "${HERE}/scripts/rehearse.py" --runbook "$RUNBOOK" --root "$HERE" \
    --out "${WORK}/rehearsal-round2.json" --tag round2-decayed
else
  python3 "${HERE}/scripts/rehearse.py" --runbook "$RUNBOOK" --root "$HERE" \
    --out "${WORK}/rehearsal-round2.json" --tag round2-decayed
fi
R2_RC=$?
set -e

STALE_STEP="$(rq "${WORK}/rehearsal-round2.json" 'next((s["step"] for s in d["steps"] if s["verdict"]=="STALE-COMMAND-SILENT"), "")')"
STALE_CMD="$(rq "${WORK}/rehearsal-round2.json" 'next((s["command"] for s in d["steps"] if s["verdict"]=="STALE-COMMAND-SILENT"), "")')"

if [ "$CONTROL" = "decay-undetected" ]; then
  [ "$R2_RC" -eq 0 ] || fail "RBR_BLIND=1 did not produce a green rehearsal; the control cannot show what it claims"
  printf '\n\033[1;31m!! %s\033[0m\n' "RBR_CONTROL=decay-undetected: the flag was renamed, the quarantine step quarantined nothing, the consumer is still wedged -- and the rehearsal reported $(rq "${WORK}/rehearsal-round2.json" 'd["outcome"]'). This is the SUCCESS ASSERTION of the validated run shown to be load-bearing: remove the postcondition-and-interface reasoning and keep everything else, and the run that catches the decay becomes the run that reports five green steps. NOT PROVEN: that any OTHER weakening of the classifier would also be caught -- one mutation was applied, not a family." >&2
  exit 1
fi

[ "$R2_RC" -eq 1 ] || fail "the rehearsal returned ${R2_RC} on a runbook whose flag was renamed under it. A decay that produces no signal is the whole subject of this repository."
[ -n "$STALE_STEP" ] || fail "the rehearsal failed but did not classify any step as STALE-COMMAND-SILENT; it caught the symptom and not the cause"
note "caught. Step: ${STALE_STEP}"
note "The exact command that no longer works:"
note "  ${STALE_CMD}"

# =============================================================================
say "10/13  WHICH MECHANISM ACTED: two decays, one symptom, opposite causes"
note "Step ${STALE_STEP} exited 0, printed a cheerful line, and did not reach its postcondition. That is ALSO what a broken service looks like. Two direct observations separate them."
note ""
note "  observation 1 -- the tool's own declared interface:"
note "    accepted: $(docker exec "$C_WORKER" python3 /app/admin.py flags quarantine | tr '\n' ' ')"
note "    passed by the runbook: --job-id --reason"
note "  observation 2 -- the tool's audit of what it PARSED:"
docker exec "$C_WORKER" python3 /app/admin.py audit --limit=1 > "${WORK}/audit-flag-decay.json"
note "    $(cat "${WORK}/audit-flag-decay.json")"
note "  the reason landed; the job id did not. The argument was DROPPED, not refused."
AUD_Q="$(rq "${WORK}/audit-flag-decay.json" 'd["result"]["quarantined"]')"
[ "$AUD_Q" -eq 0 ] || fail "the audit says ${AUD_Q} jobs were quarantined; the flag decay did not do what this section claims"

note ""
note "Now the OTHER cause, with the runbook untouched: revert the flag rename and"
note "change where the tool WRITES (rbr:deadletter -> rbr:deadletter:v2), which is a"
note "service change, not a runbook change."
sed -i.bak 's/^QUARANTINE_JOB_FLAG = "job"$/QUARANTINE_JOB_FLAG = "job-id"/' "${WORK}/app/admin.py"
/bin/rm "${WORK}/app/admin.py.bak"
python3 - "${WORK}/app/admin.py" <<'PY'
import sys
p = sys.argv[1]
s = open(p).read()
old = 'r.cmd("LPUSH", Q_DEAD, json.dumps(d, separators=(",", ":")))'
new = 'r.cmd("LPUSH", Q_DEAD + ":v2", json.dumps(d, separators=(",", ":")))'
assert s.count(old) == 1, "the write site to decay was not found exactly once"
open(p, "w").write(s.replace(old, new))
PY
note "deployed flags now: $(docker exec "$C_WORKER" python3 /app/admin.py flags quarantine | tr '\n' ' ')  (the runbook's flags are accepted again)"

set +e
python3 "${HERE}/scripts/rehearse.py" --runbook "$RUNBOOK" --root "$HERE" \
  --out "${WORK}/rehearsal-round3.json" --tag round3-service-changed \
  --only s2-identify,s3-quarantine
R3_RC=$?
set -e
R3_V="$(rq "${WORK}/rehearsal-round3.json" 'next((s["verdict"] for s in d["steps"] if s["step"]=="s3-quarantine"), "")')"
[ "$R3_RC" -eq 1 ] || fail "the service-side decay produced no finding at all"
[ "$R3_V" = "INEFFECTIVE" ] \
  || fail "s3-quarantine classified ${R3_V} on a run where every flag is accepted and the service writes elsewhere. It must be INEFFECTIVE: the runbook is right and the service is not. Sending an operator to edit a document during this incident is the harm this demo exists to name."
docker exec "$C_WORKER" python3 /app/admin.py audit --limit=1 > "${WORK}/audit-service-decay.json"
note "round 3, s3-quarantine verdict: ${R3_V}"
note "  audit: $(cat "${WORK}/audit-service-decay.json")"
note "  the tool was told the right thing, DID it, reported quarantined=$(rq "${WORK}/audit-service-decay.json" 'd["result"]["quarantined"]'), and the state the runbook checks did not change."
note ""
note "  same symptom (exit 0, postcondition unmet), opposite verdicts:"
note "    round 2  STALE-COMMAND-SILENT   flag absent from the tool's interface   -> fix the RUNBOOK"
note "    round 3  INEFFECTIVE            every flag accepted, audit shows it acted -> fix the SERVICE"

# =============================================================================
say "11/13  The gate: a reference runbook_rehearsal row over this run's own evidence"
python3 "${HERE}/scripts/assemble-evidence.py" \
  --rehearsal "${WORK}/rehearsal-round2.json" --selfcheck "${WORK}/selfcheck2.json" \
  --null-arm "${WORK}/nullarm-record.json" --out "${WORK}/evidence-round2.json" >/dev/null

GATE_RB="$RUNBOOK"
if [ "$CONTROL" = "stale-record" ]; then
  cp "$RUNBOOK" "${WORK}/queue-wedged.edited.yaml"
  printf '\n# 2026-08-28: step s4 now uses `docker restart --time 5`; clarified after review.\n' \
    >> "${WORK}/queue-wedged.edited.yaml"
  GATE_RB="${WORK}/queue-wedged.edited.yaml"
  note "RBR_CONTROL=stale-record: the runbook was edited AFTER it was rehearsed -- a one-line clarification, the kind nobody re-rehearses for."
fi

note "over the round-1 evidence (the runbook as it was, before the decay):"
set +e
python3 "${HERE}/scripts/runbook-rehearsal-row.py" --runbook "$GATE_RB" \
  --citations "${WORK}/citations.json" --evidence "${WORK}/evidence-round1.json" \
  --cadence-days "$CADENCE_DAYS"
G1_RC=$?
set -e
if [ "$CONTROL" = "stale-record" ]; then
  [ "$G1_RC" -eq 1 ] || fail "the gate accepted a rehearsal record of a DIFFERENT revision of the runbook (rc=${G1_RC}). A date check alone would have passed this, which is why P3 exists."
  printf '\n\033[1;31m!! %s\033[0m\n' "RBR_CONTROL=stale-record: the record is 0 days old -- as fresh as any record can be -- and it rehearsed a runbook that is no longer the one in the tree. \`exercise_cadence: quarterly\` is satisfied; the runbook is not exercised. NOT PROVEN: that the edit MATTERED. It was a comment. A content hash cannot tell a comment from a renamed flag, and treating both as stale is the conservative direction, not the accurate one." >&2
  exit 1
fi
[ "$G1_RC" -eq 0 ] || fail "the reference row rejected the validated run's own evidence"

note ""
note "over the round-2 evidence (the same runbook, one flag renamed under it):"
set +e
python3 "${HERE}/scripts/runbook-rehearsal-row.py" --runbook "$GATE_RB" \
  --citations "${WORK}/citations.json" --evidence "${WORK}/evidence-round2.json" \
  --cadence-days "$CADENCE_DAYS"
G2_RC=$?
set -e
[ "$G2_RC" -eq 1 ] || fail "the gate PASSED a rehearsal that found the runbook stale (rc=${G2_RC})"

note ""
note "and over the 21 fixtures, whose verdicts are known before the row is run:"
FX_BAD=0; FX_N=0
for f in "${HERE}"/fixtures/case-*.json; do
  FX_N=$(( FX_N + 1 ))
  want="$(rq "$f" 'd["expect"]')"
  set +e
  python3 "${HERE}/scripts/runbook-rehearsal-row.py" --case "$f" >/dev/null 2>&1
  rc=$?
  set -e
  case "$rc" in 0) got=PASS ;; 2) got=NA ;; *) got=FAIL ;; esac
  if [ "$want" != "$got" ]; then
    FX_BAD=$(( FX_BAD + 1 ))
    printf '   %-38s want=%-4s got=%-4s  MISMATCH\n' "$(basename "$f")" "$want" "$got"
  fi
done
note "${FX_N} fixtures, ${FX_BAD} mismatch(es)"
[ "$FX_BAD" -eq 0 ] || fail "the reference row disagrees with ${FX_BAD} fixture(s) whose answers are known"

# =============================================================================
say "12/13  The gate's NON-VACUITY: each predicate removed, on the same bytes"
bash "${HERE}/scripts/gate-non-vacuity.sh" \
  || fail "a predicate of the reference row is not load-bearing; the row's green is not evidence"

# =============================================================================
say "13/13  What was proven"
cat <<EOF

  A runbook written as five commands with five postconditions was REHEARSED
  against a failure that was confirmed, by direct observation, to have taken
  effect -- and against a null arm that showed the system does not recover on
  its own.

    the failure               a consumer wedged on a poison job
    confirmed by              4 observations of the service (heartbeat frozen,
                              nothing completing, backlog climbing, work claimed)
    the null arm              ${NA_DUR}s, no procedure, still broken
    the procedure             ${N_STEPS} steps, recovery in ${R1_TTR}s
    then one flag renamed     admin.py --job-id -> --job, one line
    the rehearsal             ${STALE_STEP}: STALE-COMMAND-SILENT, exit 0, nothing quarantined
    which mechanism           the tool's flag manifest and its parse audit, both
                              read directly; not inferred from an exit code
    the counter-case          the same symptom from a SERVICE change classified
                              INEFFECTIVE, on the same runbook, in the same run

  Nothing here required kubernetes, a cloud, or a paid service. The whole
  mechanism is three pinned containers and a YAML file with postconditions in it.

  The controls, each of which runs this entire pipeline and then refuses:

    RBR_CONTROL=no-breakage        the failure was not induced; the runbook was
                                   rehearsed against a healthy system
    RBR_CONTROL=no-postconditions  five correct commands, five exit codes of 0,
                                   ALL-STEPS-PASSED, service still down
    RBR_CONTROL=dead-citation      §10's own Row question, shown failing
    RBR_CONTROL=self-healing       PROMOTED: the failure heals itself and every
                                   step passes having caused nothing
    RBR_CONTROL=stale-record       fresh in time, about a different revision
    RBR_CONTROL=decay-undetected   the success assertion, mutated, shown to be
                                   the thing that catches the decay

  ./teardown.sh removes the three containers and the network, and COUNTS what
  survives.

EOF
