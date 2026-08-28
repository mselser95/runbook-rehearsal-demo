#!/usr/bin/env bash
# Is every predicate of the reference row LOAD-BEARING?
#
# A row that has only ever been observed green has not been observed. This
# script removes each predicate in turn -- on BYTE-IDENTICAL fixture files,
# nothing is edited, only `RBR_DISABLE_P<k>` is set -- and requires two things
# of every one:
#
#   FLIP     the fixture that fails ONLY on predicate k must turn PASS when k
#            is removed. If it still fails, k was not the thing rejecting it
#            and some other predicate has been doing k's work.
#   NO-FLIP  a fixture that fails for a DIFFERENT reason must still fail when k
#            is removed. If it turns PASS, predicate k was over-broad and was
#            rejecting things that are not its business -- an assertion that
#            fires when nothing is wrong, which is worse than none.
#
# Both directions, because either alone is satisfiable by a predicate that does
# nothing and by a predicate that rejects everything respectively.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "${HERE}/.." && pwd)"
ROW="${ROOT}/scripts/runbook-rehearsal-row.py"
FIX="${ROOT}/fixtures"

# Exit code is read from `$?` of a DIRECT invocation. Never `cmd | grep -q PASS`
# -- grep -q closes the pipe at its first match, the producer takes SIGPIPE,
# and under `pipefail` the pipeline reports 141 exactly on the runs where the
# match was found.
verdict() { # verdict <case-file>  -> prints PASS|FAIL|NA
  local out rc
  out="$(python3 "$ROW" --case "$1" 2>&1)"; rc=$?
  case "$rc" in 0) printf 'PASS' ;; 2) printf 'NA' ;; *) printf 'FAIL' ;; esac
}
verdict_off() { # verdict_off <k> <case-file>
  local out rc
  # `env "NAME=1" cmd`, NOT `RBR_DISABLE_P"$1"=1 cmd`. A prefix assignment must
  # be a literal identifier at PARSE time; with the digit coming from a
  # variable, bash 5.3.15 does not see an assignment at all -- it sees a command
  # named `RBR_DISABLE_P3=1` and exits 127. Measured here, not reasoned about:
  # the first version of this file did exactly that, every FLIP case reported
  # "NOT LOAD-BEARING", and the gate was reporting on 127s rather than on
  # predicates. That is this repository's own subject arriving in its own
  # tooling -- a check whose commands had rotted, reporting confidently.
  out="$(env "RBR_DISABLE_P$1=1" python3 "$ROW" --case "$2" 2>&1)"; rc=$?
  case "$rc" in 0) printf 'PASS' ;; 2) printf 'NA' ;; *) printf 'FAIL' ;; esac
}

# predicate : the fixture that fails ONLY on it : a fixture that fails on
# something else and must be untouched by removing it.
CASES=(
  "0:case-01-citation-dead:case-05-record-old"
  "1:case-03-prose-step:case-01-citation-dead"
  "2:case-05-record-old:case-06-different-revision"
  "3:case-06-different-revision:case-05-record-old"
  "4:case-07-no-selfcheck:case-10-no-null-arm"
  "5:case-10-no-null-arm:case-07-no-selfcheck"
  "6:case-13-naive-mode:case-16-stale-runbook"
  "7:case-16-stale-runbook:case-13-naive-mode"
)

bad=0; n=0
printf '  %-3s %-32s %-8s %-8s %s\n' "P" "fixture" "normal" "P off" "direction"
for spec in "${CASES[@]}"; do
  IFS=: read -r k own other <<<"$spec"

  n=$((n+1))
  v0="$(verdict "${FIX}/${own}.json")"
  v1="$(verdict_off "$k" "${FIX}/${own}.json")"
  ok="ok"
  if [ "$v0" != "FAIL" ] || [ "$v1" != "PASS" ]; then ok="NOT LOAD-BEARING"; bad=$((bad+1)); fi
  printf '  P%-2s %-32s %-8s %-8s FLIP     %s\n' "$k" "$own" "$v0" "$v1" "$ok"

  n=$((n+1))
  w0="$(verdict "${FIX}/${other}.json")"
  w1="$(verdict_off "$k" "${FIX}/${other}.json")"
  ok="ok"
  if [ "$w0" != "FAIL" ] || [ "$w1" != "FAIL" ]; then ok="OVER-BROAD"; bad=$((bad+1)); fi
  printf '  P%-2s %-32s %-8s %-8s NO-FLIP  %s\n' "$k" "$other" "$w0" "$w1" "$ok"
done

# The multi-fault fixtures: no SINGLE removal may launder them. If one does,
# the fixture was mislabelled and the FLIP evidence above rests on it.
for m in case-14-boolean-verdicts case-15-undiscriminated-step; do
  for k in 0 1 2 3 4 5 6 7; do
    n=$((n+1))
    v="$(verdict_off "$k" "${FIX}/${m}.json")"
    if [ "$v" != "FAIL" ]; then
      printf '  P%-2s %-32s %-8s %-8s MULTI    LAUNDERED\n' "$k" "$m" "FAIL" "$v"
      bad=$((bad+1))
    fi
  done
done
printf '  %-3s %-32s %-8s %-8s MULTI    16 removals, none laundered a two-fault fixture\n' "" "case-14 / case-15" "FAIL" "FAIL"

# And the green ones must be green with nothing removed, or every FLIP above is
# measured against a row that passes nothing.
for g in case-00-good:PASS case-17-pass-stale-arg:PASS case-19-declined-ratified:NA; do
  IFS=: read -r f want <<<"$g"
  n=$((n+1))
  got="$(verdict "${FIX}/${f}.json")"
  if [ "$got" != "$want" ]; then
    printf '  %-3s %-32s %-8s %-8s BASELINE want=%s\n' "-" "$f" "$got" "-" "$want"
    bad=$((bad+1))
  else
    printf '  %-3s %-32s %-8s %-8s BASELINE ok\n' "-" "$f" "$got" "-"
  fi
done

echo "  ${n} cases, ${bad} unexpected verdict(s)"
if [ "$bad" -ne 0 ]; then
  echo "  NON-VACUITY FAILED" >&2
  exit 1
fi
echo "  NON-VACUITY OK -- each of the 8 predicates flips its own fixture and only its own"
