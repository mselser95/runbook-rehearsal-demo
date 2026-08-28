#!/usr/bin/env python3
"""A REFERENCE probe row for `tier-policy.yaml`'s
`runbooks: {required: true, exercise_cadence: quarterly}`.

It is a reference row and not a shipped one: nothing in
`_shared/probes/verify-standard.sh` reads it, and the README says so plainly.
It is written in that file's shape -- named rows, PASS/FAIL/NA, exit 0/1/2 --
so that adopting it is a copy rather than a translation.

WHAT IT READS. Artifacts only, the way every row in verify-standard.sh does:
a runbook, a citation report, and a rehearsal evidence record. It never runs
the service. A row that needs the system up cannot run in CI, and a row that
cannot run in CI is a row whose failure nobody sees.

THE EIGHT PREDICATES, and the vacuous form each one exists to reject:

  P0 citations-resolve   a runbook pointing at a deleted dashboard, a renamed
                         metric, a doc anchor somebody tidied away; and a
                         runbook that cites NOTHING, which resolves perfectly
  P1 executable          prose. A step with no postcondition cannot fail, so a
                         rehearsal of it cannot succeed either
  P2 fresh               `exercise_cadence: quarterly` with a rehearsal from
                         eighteen months ago -- or from never
  P3 same-runbook        a rehearsal record that is FRESH IN TIME and about a
                         DIFFERENT REVISION of the runbook. This is the one
                         that gets past a date check, and it is the normal
                         outcome of editing a runbook after rehearsing it
  P4 self-check          a rehearsal against a system that was never broken.
                         Requires the failure to have been CONFIRMED by direct
                         observation, with the observations named
  P5 attribution         a failure that healed on its own while the runbook was
                         being read. Requires a null arm showing the system did
                         NOT recover without the procedure, and covering at
                         least as long as the procedure took to recover it.
                         When the rehearsal did NOT recover the system there is
                         no recovery time to cover, and the duration comparison
                         is skipped rather than faked -- comparing against a
                         number that does not exist is how a control arm turns
                         into a formality
  P6 discriminated       a record that says "step 3 failed" and cannot say
                         whether the runbook or the service is wrong
  P7 outcome             the rehearsal found the runbook stale. The gate fails,
                         which is the entire point of running it

RBR_DISABLE_P<k>=1 removes predicate k. `gate-non-vacuity.sh` uses it to show
each one is load-bearing on byte-identical inputs, in both directions.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import sys

VOCAB = {
    "PASS", "PASS-STALE-ARG", "STALE-COMMAND-HARD", "STALE-COMMAND-SILENT",
    "COMMAND-FAILED", "INEFFECTIVE", "UNDISCRIMINATED", "NO-POSTCONDITION",
    "UNCHECKED",
}
GOOD = {"PASS", "PASS-STALE-ARG"}

ROWS = []


def row(name, verdict, detail):
    ROWS.append((name, verdict, detail))


def off(k):
    return os.environ.get("RBR_DISABLE_P%d" % k) == "1"


def parse_ts(s):
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(s, fmt).replace(tzinfo=dt.timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


def evaluate(case):
    now = parse_ts(case.get("now")) or dt.datetime.now(dt.timezone.utc)
    cadence = int(case.get("cadence_days", 92))
    rb = case.get("runbook")
    rb_sha = case.get("runbook_sha256")
    cit = case.get("citations")
    ev = case.get("evidence")

    # NA: a ratified decline. The framework's `required_or_declined` shape --
    # not applicable is an ANSWER, and it has to be a recorded one with an
    # owner and an expiry, never an absence.
    dec = case.get("decline")
    if dec:
        if dec.get("owner") and parse_ts(dec.get("expires")) and parse_ts(dec["expires"]) > now:
            row("runbook-rehearsal", "NA",
                "declined by %s until %s: %s" % (dec["owner"], dec["expires"],
                                                 dec.get("reason", "no reason given")))
            return 2
        row("runbook-rehearsal", "FAIL",
            "a decline with no owner, no expiry, or an expired one is not a "
            "decline -- it is a permanent silent exemption")
        return 1

    fails = 0

    # --- P0 -------------------------------------------------------------------
    if not off(0):
        if not cit:
            row("runbook-citations-resolve", "FAIL",
                "no citation report exists; the §10 Row question was not asked")
            fails += 1
        elif int(cit.get("checked", 0)) == 0:
            row("runbook-citations-resolve", "FAIL",
                "ZERO citations checked -- nothing-checked is not "
                "everything-resolves")
            fails += 1
        elif int(cit.get("dead", 0)) > 0:
            dead = [r["id"] for r in cit.get("results", []) if not r.get("resolves")]
            row("runbook-citations-resolve", "FAIL",
                "%d of %d citations do not resolve: %s"
                % (cit["dead"], cit["checked"], ", ".join(dead) or "unnamed"))
            fails += 1
        else:
            row("runbook-citations-resolve", "PASS",
                "%d/%d citations resolve" % (cit["checked"], cit["checked"]))

    # --- P1 -------------------------------------------------------------------
    if not off(1):
        steps = (rb or {}).get("steps") or []
        if not rb:
            row("runbook-executable", "FAIL",
                "the repo declares no runbook, and the tier requires one")
            fails += 1
        elif not steps:
            row("runbook-executable", "FAIL", "the runbook has no steps")
            fails += 1
        else:
            bad = []
            for s in steps:
                if not (s.get("command") or "").strip():
                    bad.append("%s: no command" % s.get("id"))
                elif not ((s.get("postcondition") or {}).get("expect") or "").strip():
                    bad.append("%s: no postcondition" % s.get("id"))
            if bad:
                row("runbook-executable", "FAIL",
                    "%d of %d steps are prose, not procedure: %s"
                    % (len(bad), len(steps), "; ".join(bad)))
                fails += 1
            else:
                row("runbook-executable", "PASS",
                    "%d steps, each with a command and a postcondition" % len(steps))

    # Everything below needs an evidence record at all.
    if not ev:
        row("runbook-rehearsed", "FAIL",
            "no rehearsal evidence exists. `exercise_cadence: quarterly` is "
            "satisfied by nothing, which is how every stale runbook starts")
        fails += 1
        for name, verdict, detail in ROWS:
            print("  %-34s %-5s %s" % (name, verdict, detail))
        return 1

    # --- P2 -------------------------------------------------------------------
    if not off(2):
        done = parse_ts(ev.get("completed_at"))
        if not done:
            row("runbook-rehearsal-fresh", "FAIL",
                "the record carries no parseable completion time")
            fails += 1
        else:
            age = (now - done).days
            if age > cadence:
                row("runbook-rehearsal-fresh", "FAIL",
                    "last rehearsal was %d days ago; cadence allows %d"
                    % (age, cadence))
                fails += 1
            else:
                row("runbook-rehearsal-fresh", "PASS",
                    "last rehearsal %d day(s) ago (cadence %d)" % (age, cadence))

    # --- P3 -------------------------------------------------------------------
    if not off(3):
        if not rb_sha:
            row("runbook-rehearsal-subject", "FAIL",
                "the runbook's own hash is unknown, so no record can be tied "
                "to it")
            fails += 1
        elif ev.get("runbook_sha256") != rb_sha:
            row("runbook-rehearsal-subject", "FAIL",
                "the record rehearsed %s; the runbook in the tree is %s. Fresh "
                "in time, stale in content -- the runbook was edited after it "
                "was last exercised"
                % ((ev.get("runbook_sha256") or "nothing")[:12], rb_sha[:12]))
            fails += 1
        else:
            row("runbook-rehearsal-subject", "PASS",
                "the record rehearses THIS runbook (sha256 %s)" % rb_sha[:12])

    # --- P4 -------------------------------------------------------------------
    if not off(4):
        inf = ev.get("induced_failure") or {}
        obs = inf.get("observations") or []
        if not inf:
            row("runbook-rehearsal-selfcheck", "FAIL",
                "the record does not say a failure was induced. A runbook "
                "rehearsed against a healthy system proves the commands parse")
            fails += 1
        elif not inf.get("confirmed"):
            row("runbook-rehearsal-selfcheck", "FAIL",
                "the induced failure was NOT confirmed to have taken effect")
            fails += 1
        elif inf.get("method") != "direct-observation":
            row("runbook-rehearsal-selfcheck", "FAIL",
                "the failure was confirmed by %r. Submitting a fault is "
                "ACCEPTANCE; the system being broken is a different fact"
                % inf.get("method"))
            fails += 1
        elif len(obs) < 2:
            row("runbook-rehearsal-selfcheck", "FAIL",
                "%d confirming observation(s); one signal can be the signal "
                "itself being broken" % len(obs))
            fails += 1
        else:
            row("runbook-rehearsal-selfcheck", "PASS",
                "failure induced and confirmed by %d direct observations: %s"
                % (len(obs), "; ".join(o.get("name", "?") for o in obs)))

    # --- P5 -------------------------------------------------------------------
    if not off(5):
        na = ev.get("null_arm") or {}
        if not na:
            row("runbook-rehearsal-attribution", "FAIL",
                "no null arm. Every step can pass while the system recovers on "
                "its own, and the record cannot tell those apart")
            fails += 1
        elif na.get("recovered_without_procedure"):
            row("runbook-rehearsal-attribution", "FAIL",
                "the system recovered WITHOUT the procedure after %ss. The "
                "rehearsal measured time passing"
                % na.get("duration_s"))
            fails += 1
        elif (ev.get("time_to_recovery_s") is not None
              and float(na.get("duration_s", 0)) < float(ev["time_to_recovery_s"])):
            row("runbook-rehearsal-attribution", "FAIL",
                "the null arm ran %ss and the procedure recovered the system "
                "in %ss; a shorter control cannot exclude a slower spontaneous "
                "recovery" % (na.get("duration_s"), ev["time_to_recovery_s"]))
            fails += 1
        else:
            row("runbook-rehearsal-attribution", "PASS",
                "null arm of %ss vs recovery in %s: still broken without the "
                "procedure%s"
                % (na.get("duration_s"),
                   ("%ss" % ev["time_to_recovery_s"])
                   if ev.get("time_to_recovery_s") is not None else "n/a",
                   "" if ev.get("time_to_recovery_s") is not None else
                   " (this rehearsal did not recover the system, so there is "
                   "no recovery time to cover)"))

    steps = ev.get("steps") or []

    # --- P6 -------------------------------------------------------------------
    if not off(6):
        if not steps:
            row("runbook-rehearsal-discriminated", "FAIL",
                "the record contains zero steps")
            fails += 1
        elif ev.get("mode") != "postconditions-asserted":
            row("runbook-rehearsal-discriminated", "FAIL",
                "mode=%r: the rehearsal judged steps on exit status. Every "
                "command in a wedged system exits 0 if you let it"
                % ev.get("mode"))
            fails += 1
        else:
            nov = [s.get("step") for s in steps if s.get("verdict") not in VOCAB]
            mute = [s.get("step") for s in steps
                    if s.get("verdict") in ("UNDISCRIMINATED", "UNCHECKED")]
            if nov:
                row("runbook-rehearsal-discriminated", "FAIL",
                    "%d step(s) carry no verdict from the vocabulary (%s): a "
                    "pass/fail boolean cannot name which mechanism acted"
                    % (len(nov), ", ".join(str(x) for x in nov)))
                fails += 1
            elif mute:
                row("runbook-rehearsal-discriminated", "FAIL",
                    "%d step(s) could not be attributed (%s): a stale runbook "
                    "and a broken service are indistinguishable there"
                    % (len(mute), ", ".join(str(x) for x in mute)))
                fails += 1
            else:
                row("runbook-rehearsal-discriminated", "PASS",
                    "%d steps, each with an attributed verdict" % len(steps))

    # --- P7 -------------------------------------------------------------------
    if not off(7):
        bad = [(s.get("step"), s.get("verdict")) for s in steps
               if s.get("verdict") not in GOOD]
        if bad:
            row("runbook-rehearsal-outcome", "FAIL",
                "the runbook does not work: %s"
                % "; ".join("%s=%s" % b for b in bad))
            fails += 1
        elif not steps:
            row("runbook-rehearsal-outcome", "FAIL", "zero steps rehearsed")
            fails += 1
        else:
            stale_args = [s.get("step") for s in steps
                          if s.get("verdict") == "PASS-STALE-ARG"]
            row("runbook-rehearsal-outcome", "PASS",
                "%d/%d steps reached their postcondition%s"
                % (len(steps), len(steps),
                   "" if not stale_args else
                   " (%s carry a dead argument -- a warning, not a failure)"
                   % ", ".join(stale_args)))

    for name, verdict, detail in ROWS:
        print("  %-34s %-5s %s" % (name, verdict, detail))
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", help="a self-contained fixture")
    ap.add_argument("--runbook")
    ap.add_argument("--citations")
    ap.add_argument("--evidence")
    ap.add_argument("--now")
    ap.add_argument("--cadence-days", type=int, default=92)
    a = ap.parse_args()

    if a.case:
        case = json.load(open(a.case))
        case.setdefault("cadence_days", a.cadence_days)
        if a.now:
            case["now"] = a.now
        return evaluate(case)

    if not (a.runbook and a.evidence):
        sys.stderr.write("need --case, or --runbook and --evidence\n")
        return 2
    import yaml
    raw = open(a.runbook, "rb").read()
    case = {
        "now": a.now,
        "cadence_days": a.cadence_days,
        "runbook": yaml.safe_load(raw),
        "runbook_sha256": hashlib.sha256(raw).hexdigest(),
        "citations": json.load(open(a.citations)) if a.citations and os.path.exists(a.citations) else None,
        "evidence": json.load(open(a.evidence)),
    }
    return evaluate(case)


if __name__ == "__main__":
    sys.exit(main())
