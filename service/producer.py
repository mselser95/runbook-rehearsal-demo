#!/usr/bin/env python3
"""rbr-producer: constant, boring load.

It exists so that queue DEPTH is a signal. With no producer, a wedged consumer
leaves the queue at zero and the incident is invisible; the climbing backlog is
what wakes somebody at 3am, and it is the first thing the runbook confirms.
"""

import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from resp import Resp, Q_READY  # noqa: E402

HOST = os.environ.get("RBR_REDIS_HOST", "rbr-redis")
PORT = int(os.environ.get("RBR_REDIS_PORT", "6379"))
INTERVAL = float(os.environ.get("RBR_PRODUCE_INTERVAL", "1.0"))

r = None
for _ in range(60):
    try:
        r = Resp(HOST, PORT)
        r.cmd("PING")
        break
    except Exception:
        time.sleep(0.5)
if r is None:
    sys.stderr.write("[producer] cannot reach redis\n")
    sys.exit(1)

sys.stdout.write("[producer] pushing one job every %.2fs\n" % INTERVAL)
sys.stdout.flush()
while True:
    job = {"id": "job-" + uuid.uuid4().hex[:10], "op": "work", "ms": 20}
    r.cmd("LPUSH", Q_READY, json.dumps(job, separators=(",", ":")))
    time.sleep(INTERVAL)
