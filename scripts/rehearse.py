#!/usr/bin/env python3
"""The rehearsal harness: induce nothing, assert everything.

It executes a runbook step by step and, for each step, records FOUR facts that
are usually collapsed into one:

  1. what the command did          (exit status, stdout, stderr)
  2. what the SYSTEM did           (the postcondition, polled from the service)
  3. what the TOOL accepts         (its own declared flag set)
  4. how long each of those took

Collapsing 1 and 2 is the defect the `no-postconditions` control demonstrates.
Collapsing 3 into 1 is why a silently-dropped flag reads as a broken service.

VARIABLE SUBSTITUTION is done in PYTHON, before the shell ever sees the string,
and the substituted command is what gets recorded. Writing this as
`JOB_ID=$(...) docker exec ... --job-id=$JOB_ID` in a shell would expand
`$JOB_ID` in the caller's environment BEFORE the assignment takes effect --
a prefix assignment is not visible to the rest of its own command line -- and
the runbook would quarantine an empty id while looking correct in the log.

POSTCONDITIONS ARE POLLED to a deadline. `docker restart` returns when the
daemon accepted the restart; the consumer being back in its loop happens later.
Asserting the exit code of an asynchronous operation asserts the SUBMISSION.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from classify import classify  # noqa: E402

try:
    import yaml
except ImportError:
    sys.stderr.write("PyYAML is required to read the runbook\n")
    sys.exit(2)


def sh(cmd, cwd, timeout=90):
    p = subprocess.run(["bash", "-c", cmd], cwd=cwd, capture_output=True,
                       text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def dig(obj, path):
    """'jobs.0.id' -> obj['jobs'][0]['id']; None if any hop is absent."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        else:
            return None
    return cur


def substitute(cmd, vars_):
    for k, v in vars_.items():
        cmd = cmd.replace("${%s}" % k, "" if v is None else str(v))
    return cmd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runbook", required=True)
    ap.add_argument("--root", required=True, help="cwd for every command")
    ap.add_argument("--out", required=True)
    ap.add_argument("--observe", default="python3 scripts/observe.py --what snapshot")
    ap.add_argument("--tag", default="rehearsal")
    ap.add_argument("--only", default=None,
                    help="comma-separated step ids; the rest are skipped")
    ap.add_argument("--allow-no-postconditions", action="store_true",
                    help="the naive mode: run the commands, assert nothing, "
                         "and report on the exit codes. This is what a prose "
                         "runbook becomes when it is scripted without thought.")
    a = ap.parse_args()

    raw = open(a.runbook, "rb").read()
    rb = yaml.safe_load(raw)
    started = time.time()

    only = set(a.only.split(",")) if a.only else None

    def observe(cmd=None):
        rc, out, err = sh(cmd or a.observe, a.root, timeout=90)
        if rc != 0:
            return None, (err.strip() or out.strip() or "exit %d" % rc)
        try:
            return json.loads(out), None
        except Exception as e:
            return None, "unparseable observation: %s" % e

    base, base_err = observe()
    start_baseline = (base or {}).get("worker_starts", 0)
    dead_baseline = (base or {}).get("deadletter", 0)

    vars_ = {}
    steps_out = []
    for st in rb.get("steps", []):
        sid = st.get("id")
        if only is not None and sid not in only:
            continue
        cmd = substitute(st.get("command", ""), vars_)
        rec = {"step": sid, "intent": (st.get("intent") or "").strip(),
               "command": cmd}

        # 3. what the tool accepts -- BEFORE running anything, so a step that
        #    wedges the tool cannot destroy the evidence about the interface.
        iface = st.get("interface") or {}
        rec["flags_used"] = iface.get("flags_used") or []
        if iface.get("probe"):
            irc, iout, ierr = sh(iface["probe"], a.root, timeout=60)
            rec["interface_probed"] = (irc == 0)
            rec["interface_flags"] = [l.strip() for l in iout.splitlines() if l.strip()]
            rec["interface_probe_rc"] = irc
            if irc != 0:
                rec["interface_probe_error"] = (ierr.strip() or iout.strip())[:400]
        else:
            rec["interface_probed"] = False
            rec["interface_flags"] = []

        # 1. what the command did
        t0 = time.time()
        try:
            rc, out, err = sh(cmd, a.root, timeout=120)
        except subprocess.TimeoutExpired:
            rc, out, err = 124, "", "the command did not return within 120s"
        rec["rc"] = rc
        rec["stdout"] = out[-4000:]
        rec["stderr"] = err[-4000:]
        rec["command_s"] = round(time.time() - t0, 2)

        cap = st.get("capture")
        if cap and rc == 0:
            try:
                vars_[cap["name"]] = dig(json.loads(out), cap["json_path"])
            except Exception:
                vars_[cap["name"]] = None
            rec["captured"] = {cap["name"]: vars_.get(cap["name"])}

        # 2. what the system did
        pc = st.get("postcondition")
        if not pc and not a.allow_no_postconditions:
            rec["has_postcondition"] = False
            rec["probe_ok"] = True
            rec["verdict"], rec["why"] = classify(rec)
            steps_out.append(rec)
            continue
        if not pc:
            rec["has_postcondition"] = False
            rec["probe_ok"] = True
            # The naive mode's whole point: the verdict is about the EXIT CODE.
            rec["verdict"] = "PASS" if rc == 0 else "COMMAND-FAILED"
            rec["why"] = "naive mode: no postcondition; judged on exit status alone"
            steps_out.append(rec)
            continue

        rec["has_postcondition"] = True
        rec["expect"] = pc["expect"]
        rec["says"] = (pc.get("says") or "").strip()
        poll_started = time.time()
        deadline = poll_started + float(pc.get("timeout_s", 20))
        met, polls, last_obs, perr = False, 0, None, None
        # A step may need a different observation from the default snapshot --
        # a DERIVATIVE, for instance, which no single sample can carry.
        probe_cmd = pc.get("probe")
        rec["postcondition_probe"] = probe_cmd or a.observe
        while True:
            o, perr = observe(probe_cmd)
            polls += 1
            if o is not None:
                last_obs = o
                try:
                    met = bool(eval(pc["expect"],  # noqa: S307 -- the runbook IS the input
                                    {"__builtins__": {}},
                                    {"o": o, "START_BASELINE": start_baseline,
                                     "DEAD_BASELINE": dead_baseline}))
                except Exception as e:
                    perr = "expect expression failed: %s" % e
                    met = False
                    break
            if met or time.time() >= deadline:
                break
            time.sleep(1.0)
        rec["postcondition_met"] = met
        rec["met_at"] = round(time.time(), 3) if met else None
        rec["postcondition_polls"] = polls
        # MEASURED, not the configured budget. An earlier version of this line
        # recorded `timeout_s` here under a name that reads as an elapsed time,
        # so the evidence file carried a number that looked like a measurement
        # and was a setting. Nothing consumed it, which is the only reason it
        # was harmless; the field is now what its name says, and the budget is
        # recorded separately under its own name.
        rec["postcondition_waited_s"] = round(time.time() - poll_started, 2)
        rec["postcondition_timeout_s"] = float(pc.get("timeout_s", 20))
        rec["probe_ok"] = last_obs is not None and (perr is None or met)
        if perr and not met:
            rec["probe_error"] = perr
        rec["observation"] = last_obs
        rec["verdict"], rec["why"] = classify(rec)
        steps_out.append(rec)

    summary = {}
    for r in steps_out:
        summary[r["verdict"]] = summary.get(r["verdict"], 0) + 1
    ok = all(r["verdict"] in ("PASS", "PASS-STALE-ARG") for r in steps_out) and steps_out

    # When the procedure worked, how long did it take to get the system back?
    # That, and not the wall time of the whole rehearsal, is the number a null
    # arm has to cover -- and when the procedure did NOT work, there is no such
    # number and the record says so rather than substituting the duration.
    ttr = None
    if ok:
        last_met = [r.get("met_at") for r in steps_out if r.get("met_at")]
        if last_met:
            ttr = round(max(last_met) - started, 1)

    ev = {
        "tag": a.tag,
        "baselines": {"worker_starts": start_baseline, "deadletter": dead_baseline},
        "runbook": os.path.relpath(a.runbook, a.root),
        "runbook_sha256": hashlib.sha256(raw).hexdigest(),
        "runbook_id": rb.get("id"),
        "mode": "naive-exit-codes" if a.allow_no_postconditions else "postconditions-asserted",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)),
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_s": round(time.time() - started, 1),
        "time_to_recovery_s": ttr,
        "baseline_observation": base,
        "baseline_observation_error": base_err,
        "steps": steps_out,
        "summary": summary,
        "outcome": "ALL-STEPS-PASSED" if ok else "FINDINGS",
    }
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w") as fh:
        json.dump(ev, fh, indent=2, sort_keys=True)
        fh.write("\n")

    w = max([len(r["step"]) for r in steps_out] + [4])
    print("  %-*s  %-20s  %s" % (w, "step", "verdict", "evidence"))
    for r in steps_out:
        print("  %-*s  %-20s  %s" % (w, r["step"], r["verdict"], r["why"]))
        if r["verdict"] not in ("PASS",):
            print("  %-*s  %-20s  command: %s" % (w, "", "", r["command"]))
    print("  outcome: %s   %s" % (ev["outcome"], json.dumps(summary, sort_keys=True)))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
