#!/usr/bin/env python3
"""The observer. Every postcondition in the runbook is an expression over the
JSON this prints, and every number in it is read from the SERVICE.

Two shapes:

  --what snapshot            one sample
  --what trend --seconds N   two samples N apart, with deltas

The trend shape exists because the difference between "wedged" and "slow" is a
DERIVATIVE, and a single sample cannot carry one. `rbr_jobs_processed_total` at
417 is not a symptom; 417 twice, four seconds apart, while the queue grew, is.

It scrapes the metrics endpoint over HTTP and reads the store directly, which is
not redundant: the endpoint is what the runbook's citations point at, and if the
endpoint stops publishing a series the runbook names, the citation check must
see that -- from the same place a dashboard would.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

# os.path.abspath, not a rsplit on __file__: __file__ is RELATIVE when the
# script is invoked by a relative path, and the resulting sys.path entry would
# then depend on the caller's working directory. The rehearsal invokes these
# commands through a shell from a directory the runbook does not control.
sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "service"))
from resp import (  # noqa: E402
    Resp, Q_READY, Q_INFLIGHT, Q_DEAD, K_PROCESSED, K_HEARTBEAT, K_STARTS,
)


def scrape(url, timeout=5.0):
    """Return {series: value} plus the raw text. A failure is reported, never
    raised as a stack trace: 'the endpoint is down' is an observation."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read().decode()
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        return None, "%s" % e
    out = {}
    for line in body.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2:
            try:
                out[parts[0]] = float(parts[1])
            except ValueError:
                pass
    return out, body


def sample(host, port, url):
    m, raw = scrape(url)
    o = {}
    try:
        r = Resp(host, port, timeout=4.0)
        try:
            o["queue"] = r.cmd("LLEN", Q_READY)
            o["inflight"] = r.cmd("LLEN", Q_INFLIGHT)
            o["deadletter"] = r.cmd("LLEN", Q_DEAD)
            o["processed"] = int(r.cmd("GET", K_PROCESSED) or 0)
            hb = float(r.cmd("GET", K_HEARTBEAT) or 0)
            o["heartbeat_age"] = round(time.time() - hb, 2) if hb else 1e9
            o["worker_starts"] = int(r.cmd("GET", K_STARTS) or 0)
            o["store_reachable"] = True
        finally:
            r.close()
    except Exception as e:
        o["store_reachable"] = False
        o["store_error"] = str(e)
    o["metrics_reachable"] = m is not None
    o["metrics_series"] = sorted(m.keys()) if m else []
    o["at"] = round(time.time(), 3)
    return o


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--what", choices=["snapshot", "trend"], default="snapshot")
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7931)
    ap.add_argument("--metrics", default="http://127.0.0.1:7932/metrics")
    a = ap.parse_args()

    first = sample(a.host, a.port, a.metrics)
    if a.what == "snapshot":
        sys.stdout.write(json.dumps(first, sort_keys=True) + "\n")
        return 0

    time.sleep(a.seconds)
    second = sample(a.host, a.port, a.metrics)
    out = dict(second)
    out["window_s"] = round(second["at"] - first["at"], 2)
    for k in ("queue", "processed", "deadletter", "inflight", "worker_starts"):
        if k in first and k in second:
            out[k + "_delta"] = second[k] - first[k]
    sys.stdout.write(json.dumps(out, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
