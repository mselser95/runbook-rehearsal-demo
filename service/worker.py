#!/usr/bin/env python3
"""rbr-worker: a reliable-queue consumer with a real failure mode.

The failure mode is not simulated with a `sleep` in the harness. The worker
takes a job off `rbr:queue` into `rbr:inflight` (BRPOPLPUSH -- the at-least-once
shape), and a job with `op: stall` wedges the processing loop. While wedged:

  * the heartbeat stops advancing        (the loop never comes back round)
  * `rbr:processed` stops advancing      (nothing completes)
  * `rbr:queue` depth climbs             (the producer keeps pushing)

Those three, read from the service, are the symptom. They are what the runbook's
first step confirms, and they are what the demo's self-check asserts -- because
`LPUSH`ing a poison job returns the new list length, which is ACCEPTANCE of the
submission and says nothing about the worker having picked it up.

RECOVERY ON BOOT is deliberate and load-bearing. On start the worker moves
anything left in `rbr:inflight` back to the ready queue (LMOVE ... LEFT ...
RIGHT, so it is the NEXT job popped, not the last). That is what a reliable
queue does with work whose consumer died -- and it is why restarting the worker
without quarantining the poison job first re-wedges it immediately. The runbook
step order is therefore a claim that can be wrong, which is the only kind worth
rehearsing.

RBR_POISON_TIMEOUT (seconds, 0 = never) makes the wedge self-clear. It is 0 in
the validated run. The `self-healing` control sets it, and the point of that
control is that every runbook step still passes.
"""

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from resp import (  # noqa: E402
    Resp, Q_READY, Q_INFLIGHT, Q_DEAD, K_PROCESSED, K_HEARTBEAT, K_STARTS,
)

HOST = os.environ.get("RBR_REDIS_HOST", "rbr-redis")
PORT = int(os.environ.get("RBR_REDIS_PORT", "6379"))
METRICS_PORT = int(os.environ.get("RBR_METRICS_PORT", "7932"))
POISON_TIMEOUT = float(os.environ.get("RBR_POISON_TIMEOUT", "0"))


def log(msg):
    sys.stdout.write("[worker] %s\n" % msg)
    sys.stdout.flush()


# --- metrics ------------------------------------------------------------------
# Its own connection and its own thread: while the processing loop is wedged the
# endpoint must still answer, or "the worker is stuck" and "the worker is gone"
# would look identical from outside and the runbook's first step could not tell
# them apart.
class Metrics(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.rstrip("/") not in ("/metrics", ""):
            self.send_response(404)
            self.end_headers()
            return
        try:
            r = Resp(HOST, PORT)
            try:
                qd = r.cmd("LLEN", Q_READY)
                fl = r.cmd("LLEN", Q_INFLIGHT)
                dl = r.cmd("LLEN", Q_DEAD)
                pr = int(r.cmd("GET", K_PROCESSED) or 0)
                hb = float(r.cmd("GET", K_HEARTBEAT) or 0)
                st = int(r.cmd("GET", K_STARTS) or 0)
            finally:
                r.close()
        except Exception as e:  # the endpoint reports, it does not crash
            body = "# scrape failed: %s\n" % e
            self.send_response(503)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode())
            return
        body = "".join(
            [
                "# HELP rbr_queue_depth jobs waiting on the ready queue\n",
                "rbr_queue_depth %d\n" % qd,
                "# HELP rbr_inflight_depth jobs claimed by a consumer and not yet completed\n",
                "rbr_inflight_depth %d\n" % fl,
                "# HELP rbr_deadletter_depth jobs quarantined by an operator\n",
                "rbr_deadletter_depth %d\n" % dl,
                "# HELP rbr_jobs_processed_total jobs completed since the store was created\n",
                "rbr_jobs_processed_total %d\n" % pr,
                "# HELP rbr_worker_heartbeat_seconds unix time of the last completed loop iteration\n",
                "rbr_worker_heartbeat_seconds %.3f\n" % hb,
                "# HELP rbr_worker_starts_total consumer process starts\n",
                "rbr_worker_starts_total %d\n" % st,
            ]
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):  # keep the container log about the worker
        pass


def serve_metrics():
    HTTPServer(("0.0.0.0", METRICS_PORT), Metrics).serve_forever()


# --- the consumer -------------------------------------------------------------
def main():
    r = None
    for attempt in range(60):
        try:
            r = Resp(HOST, PORT)
            r.cmd("PING")
            break
        except Exception:
            time.sleep(0.5)
    if r is None:
        log("cannot reach redis at %s:%d" % (HOST, PORT))
        return 1

    r.cmd("INCR", K_STARTS)
    r.cmd("SETNX", K_PROCESSED, 0)

    # Recover in-flight work. LEFT -> RIGHT so it is the next job popped.
    recovered = 0
    while True:
        moved = r.cmd("LMOVE", Q_INFLIGHT, Q_READY, "LEFT", "RIGHT")
        if moved is None:
            break
        recovered += 1
        if recovered > 1000:
            break
    log("start #%s; recovered %d in-flight job(s) to the ready queue"
        % (r.cmd("GET", K_STARTS), recovered))

    threading.Thread(target=serve_metrics, daemon=True).start()

    while True:
        r.cmd("SET", K_HEARTBEAT, "%.3f" % time.time())
        job = r.cmd("BRPOPLPUSH", Q_READY, Q_INFLIGHT, 1)
        if job is None:
            continue
        try:
            d = json.loads(job)
        except Exception:
            r.cmd("LREM", Q_INFLIGHT, 1, job)
            r.cmd("LPUSH", Q_DEAD, job)
            continue

        if d.get("op") == "stall":
            log("job %s: op=stall -- the processing loop is now wedged" % d.get("id"))
            started = time.time()
            while True:
                if POISON_TIMEOUT > 0 and (time.time() - started) >= POISON_TIMEOUT:
                    # The self-healing shape: the consumer gives up on its own.
                    r.cmd("LREM", Q_INFLIGHT, 1, job)
                    r.cmd("LPUSH", Q_DEAD, job)
                    log("job %s: gave up after %.1fs, self-quarantined"
                        % (d.get("id"), POISON_TIMEOUT))
                    break
                time.sleep(0.25)
                # NOTE: no heartbeat in here. That absence IS the symptom.
            continue

        time.sleep(float(d.get("ms", 20)) / 1000.0)
        r.cmd("LREM", Q_INFLIGHT, 1, job)
        r.cmd("INCR", K_PROCESSED)


if __name__ == "__main__":
    sys.exit(main() or 0)
