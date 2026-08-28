#!/usr/bin/env python3
"""rbr-admin: the operator CLI the runbook drives.

Two properties of this tool are chosen deliberately, and they are the whole
reason the demo can ask WHICH MECHANISM ACTED.

1. THE PARSER IGNORES FLAGS IT DOES NOT KNOW. This is not a strawman: argparse
   would exit 2 on `--job-id` after a rename, which is the EASY failure -- the
   command dies loudly and any rehearsal catches it. The interesting decay is
   the one that keeps exiting 0. Internal tools written with a `for a in argv`
   loop, and every shell wrapper ever written around one, behave exactly like
   this. `quarantine` with no job selected quarantines nothing and reports
   `quarantined=0`, exit 0, because that is what a tool that thinks "no matches"
   is a normal outcome does.

2. IT PUBLISHES ITS OWN INTERFACE (`admin.py flags <subcommand>`) AND AN AUDIT
   OF WHAT IT PARSED (`admin.py audit`). Both are derived from the same table
   the parser uses -- one source of truth, so the manifest cannot drift from the
   behaviour independently. These are the two DIRECT OBSERVATIONS that let a
   failed rehearsal step be attributed to a stale runbook rather than to a
   broken service. Without them, `quarantined=0` and "redis is read-only" and
   "the worker is dead" are the same line on the operator's screen.

The flag name below is a single constant used by the manifest AND the read
site, so the demo's decay is a one-line rename and nothing else -- which is what
a real rename is.
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from resp import (  # noqa: E402
    Resp, RespError, Q_READY, Q_INFLIGHT, Q_DEAD, K_PROCESSED, K_HEARTBEAT,
    K_STARTS, K_AUDIT,
)

HOST = os.environ.get("RBR_REDIS_HOST", "rbr-redis")
PORT = int(os.environ.get("RBR_REDIS_PORT", "6379"))

# --- the interface ------------------------------------------------------------
# THE line the demo's decay rewrites. `runbook/queue-wedged.yaml` step
# s3-quarantine passes `--job-id=...`; after the rename it passes an argument
# this tool has never heard of, and says nothing about it.
QUARANTINE_JOB_FLAG = "job-id"

SPEC = {
    "status": [],
    "inflight": ["format"],
    "quarantine": [QUARANTINE_JOB_FLAG, "reason"],
    "requeue": ["max"],
    "audit": ["limit"],
    "flags": [],
}


def parse(argv):
    """Return (opts, positionals). Unknown --flags are DROPPED, silently."""
    opts, pos = {}, []
    for a in argv:
        if a.startswith("--"):
            body = a[2:]
            k, _, v = body.partition("=")
            opts[k] = v if _ else "true"
        else:
            pos.append(a)
    return opts, pos


def get(opts, sub, name, default=None):
    """Read an option, but only if the subcommand actually accepts it."""
    if name not in SPEC.get(sub, []):
        return default
    return opts.get(name, default)


def audit(r, sub, parsed, result):
    r.cmd("LPUSH", K_AUDIT, json.dumps(
        {"ts": round(time.time(), 3), "cmd": sub, "parsed": parsed,
         "result": result}, separators=(",", ":"), sort_keys=True))
    r.cmd("LTRIM", K_AUDIT, 0, 200)


def main(argv):
    if not argv:
        sys.stderr.write("usage: admin.py <%s> [--flags]\n" % "|".join(sorted(SPEC)))
        return 2
    sub, rest = argv[0], argv[1:]
    if sub not in SPEC:
        sys.stderr.write("admin.py: unknown subcommand %r\n" % sub)
        return 2

    if sub == "flags":
        target = rest[0] if rest else None
        if target not in SPEC:
            sys.stderr.write("admin.py flags: unknown subcommand %r\n" % target)
            return 2
        for f in SPEC[target]:
            sys.stdout.write("--%s\n" % f)
        return 0

    opts, _pos = parse(rest)
    r = Resp(HOST, PORT)
    try:
        if sub == "status":
            out = {
                "queue": r.cmd("LLEN", Q_READY),
                "inflight": r.cmd("LLEN", Q_INFLIGHT),
                "deadletter": r.cmd("LLEN", Q_DEAD),
                "processed": int(r.cmd("GET", K_PROCESSED) or 0),
                "heartbeat_age_s": round(time.time() - float(r.cmd("GET", K_HEARTBEAT) or 0), 2),
                "worker_starts": int(r.cmd("GET", K_STARTS) or 0),
            }
            sys.stdout.write(json.dumps(out, sort_keys=True) + "\n")
            return 0

        if sub == "inflight":
            fmt = get(opts, sub, "format", "text")
            raw = r.cmd("LRANGE", Q_INFLIGHT, 0, -1) or []
            jobs = []
            for j in raw:
                try:
                    jobs.append(json.loads(j))
                except Exception:
                    jobs.append({"id": None, "raw": j})
            if fmt == "json":
                sys.stdout.write(json.dumps({"jobs": jobs}, sort_keys=True) + "\n")
            else:
                for j in jobs:
                    sys.stdout.write("%s\t%s\n" % (j.get("id"), j.get("op")))
            return 0

        if sub == "quarantine":
            job_key = QUARANTINE_JOB_FLAG.replace("-", "_")
            job_id = get(opts, sub, QUARANTINE_JOB_FLAG)
            reason = get(opts, sub, "reason", "unspecified")
            moved = 0
            if job_id:
                for j in (r.cmd("LRANGE", Q_INFLIGHT, 0, -1) or []):
                    try:
                        d = json.loads(j)
                    except Exception:
                        continue
                    if d.get("id") == job_id:
                        r.cmd("LREM", Q_INFLIGHT, 1, j)
                        d["quarantine_reason"] = reason
                        r.cmd("LPUSH", Q_DEAD, json.dumps(d, separators=(",", ":")))
                        moved += 1
            # exit 0 either way. "no job selected" is not, to this tool, an error.
            parsed = {job_key: job_id, "reason": reason}
            audit(r, sub, parsed, {"quarantined": moved})
            sys.stdout.write("quarantined=%d reason=%s\n" % (moved, reason))
            return 0

        if sub == "requeue":
            mx = int(get(opts, sub, "max", "100"))
            n = 0
            while n < mx:
                if r.cmd("LMOVE", Q_INFLIGHT, Q_READY, "LEFT", "RIGHT") is None:
                    break
                n += 1
            audit(r, sub, {"max": mx}, {"requeued": n})
            sys.stdout.write("requeued=%d\n" % n)
            return 0

        if sub == "audit":
            lim = int(get(opts, sub, "limit", "20"))
            for e in (r.cmd("LRANGE", K_AUDIT, 0, lim - 1) or []):
                sys.stdout.write(e + "\n")
            return 0
    except RespError as e:
        sys.stderr.write("admin.py: the store refused the command: %s\n" % e)
        return 3
    finally:
        r.close()
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
