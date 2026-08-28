#!/usr/bin/env python3
"""The verdict classifier -- and the answer to "which mechanism acted".

A rehearsal step that does not reach its postcondition has (at least) two
causes with the SAME visible symptom:

  (A) THE RUNBOOK IS STALE. The command names a flag, a container or a
      subcommand that no longer exists. Fix the runbook.
  (B) THE SERVICE IS BROKEN. The command is exactly right and the system did
      not get to the state it should have. Fix the service.

Both print `step s3-quarantine: FAILED` and both wake the same person. Sending
them to the wrong one of those two is how a rehearsal makes an incident longer
instead of shorter, so this file never GUESSES between them: it discriminates
by DIRECT OBSERVATION or it refuses.

The observation is the tool's own declared interface -- `admin.py flags
quarantine`, derived from the same table its parser uses -- compared against the
flags the runbook's command actually passes. A flag the runbook passes and the
tool does not accept is (A), observed, not inferred. When no interface probe was
declared for a step, the verdict is UNDISCRIMINATED, which is a finding about
the RUNBOOK's rehearsability and not a guess about the failure.

VOCABULARY (the full set; the gate requires every step to carry one of these)

  PASS               command ran, postcondition held
  PASS-STALE-ARG     postcondition held, but the command passes an argument the
                     tool does not accept -- it worked DESPITE the runbook
  STALE-COMMAND-HARD nonzero exit naming something that does not exist
  STALE-COMMAND-SILENT exit 0, postcondition unmet, and a flag the runbook
                     passes is absent from the tool's interface
  COMMAND-FAILED     nonzero exit that is not a not-found
  INEFFECTIVE        exit 0, every flag accepted, postcondition unmet
  UNDISCRIMINATED    exit 0, postcondition unmet, and nothing was asked of the
                     tool's interface -- (A) and (B) are indistinguishable here
  NO-POSTCONDITION   the step asserts nothing; it cannot pass or fail
  UNCHECKED          the postcondition PROBE itself failed; no observation exists

RBR_BLIND=1 replaces the whole thing with `rc == 0 -> PASS`, which is what a
rehearsal harness that trusts exit codes already is. It exists so the demo can
show its own success assertion is load-bearing rather than assert that it is.
"""

import argparse
import json
import os
import re
import sys

NOT_FOUND = re.compile(
    r"no such (container|service|file|object)"
    r"|unknown (subcommand|command|flag|option)"
    r"|unrecognized arguments"
    r"|command not found"
    r"|not found",
    re.I,
)

VOCAB = {
    "PASS", "PASS-STALE-ARG", "STALE-COMMAND-HARD", "STALE-COMMAND-SILENT",
    "COMMAND-FAILED", "INEFFECTIVE", "UNDISCRIMINATED", "NO-POSTCONDITION",
    "UNCHECKED",
}


def missing_flags(obs):
    used = obs.get("flags_used") or []
    accepted = obs.get("interface_flags") or []
    return [f for f in used if f not in accepted]


def classify(obs):
    """obs -> (verdict, why). Pure; every input is in the record."""
    if os.environ.get("RBR_BLIND") == "1":
        # The mutant. Kept in the shipped file, behind an env switch, because a
        # mutation that lives only in a patch nobody applied is a claim.
        return ("PASS" if obs.get("rc") == 0 else "COMMAND-FAILED",
                "RBR_BLIND=1: exit code only")

    if not obs.get("has_postcondition"):
        return ("NO-POSTCONDITION",
                "the step asserts nothing about the system, so running it "
                "cannot tell anyone whether it worked")

    if not obs.get("probe_ok", True):
        return ("UNCHECKED",
                "the postcondition probe itself failed (%s); there is no "
                "observation to judge" % (obs.get("probe_error") or "no detail"))

    rc = obs.get("rc")
    text = (obs.get("stderr") or "") + "\n" + (obs.get("stdout") or "")
    if rc != 0:
        if NOT_FOUND.search(text):
            return ("STALE-COMMAND-HARD",
                    "exit %s and the error names something that does not "
                    "exist -- the RUNBOOK is wrong" % rc)
        return ("COMMAND-FAILED",
                "exit %s, and nothing in the output says the named thing is "
                "absent -- treat as the SERVICE until shown otherwise" % rc)

    probed = bool(obs.get("interface_probed"))
    miss = missing_flags(obs) if probed else []

    if obs.get("postcondition_met"):
        if miss:
            return ("PASS-STALE-ARG",
                    "postcondition held, but %s is not in the tool's accepted "
                    "flags -- the step worked DESPITE the runbook, and the next "
                    "rename will not be so kind" % ", ".join(miss))
        return ("PASS", "command ran and the postcondition held")

    if not probed:
        return ("UNDISCRIMINATED",
                "exit 0 and the postcondition unmet, and this step declares no "
                "interface probe -- a stale runbook and a broken service are "
                "indistinguishable from here")
    if miss:
        return ("STALE-COMMAND-SILENT",
                "exit 0, postcondition unmet, and the tool does not accept %s "
                "(it accepts %s) -- the argument was DROPPED, silently"
                % (", ".join(miss), ", ".join(obs.get("interface_flags") or []) or "nothing"))
    return ("INEFFECTIVE",
            "exit 0, every flag the command passes is accepted, and the system "
            "did not reach the required state -- the SERVICE, not the runbook")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", nargs="*", default=None,
                    help="fixture observation files carrying expected_verdict")
    ap.add_argument("--classify", default=None, help="one observation file")
    a = ap.parse_args()

    if a.classify:
        obs = json.load(open(a.classify))
        v, why = classify(obs)
        sys.stdout.write(json.dumps({"verdict": v, "why": why}, sort_keys=True) + "\n")
        return 0

    if a.calibrate is None:
        sys.stderr.write("nothing asked for\n")
        return 2

    files = a.calibrate
    if not files:
        # ZERO INPUTS AND ZERO FINDINGS MUST NOT SHARE AN EXIT CODE. A harness
        # that returns 0 for "I checked nothing" turns a broken glob into a
        # green rehearsal, which is this whole repository's subject.
        sys.stderr.write("calibration was given ZERO cases -- nothing was "
                         "checked, and nothing-checked is not everything-agrees\n")
        return 2

    bad = 0
    print("  %-34s %-22s %-22s %s" % ("case", "expected", "got", ""))
    for f in files:
        obs = json.load(open(f))
        want = obs.get("expected_verdict")
        got, why = classify(obs)
        ok = (want == got)
        if not ok:
            bad += 1
        print("  %-34s %-22s %-22s %s"
              % (os.path.basename(f)[:34], want, got, "" if ok else "<-- MISMATCH"))
        if not ok:
            print("      why: %s" % why)
    print("  %d/%d as expected, %d mismatch%s"
          % (len(files) - bad, len(files), bad, "" if bad == 1 else "es"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
