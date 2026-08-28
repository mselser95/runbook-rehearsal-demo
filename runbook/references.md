# rbr-* operational references

The targets `runbook/queue-wedged.yaml` cites. They are here so the citation
check has something real to resolve, and so that "the doc the runbook points at
was deleted in a tidy-up" is a state this repo can actually reach.

<a id="queue-keys"></a>
## queue-keys

| key | type | meaning |
|---|---|---|
| `rbr:queue` | list | ready work. Producers `LPUSH`; the consumer pops from the right, so it is FIFO. |
| `rbr:inflight` | list | claimed by a consumer and not yet completed. Populated by `BRPOPLPUSH rbr:queue rbr:inflight`. |
| `rbr:deadletter` | list | quarantined by an operator, or self-quarantined by a consumer that gave up. Nothing drains this automatically. |
| `rbr:processed` | counter | completed jobs since the store was created. |
| `rbr:heartbeat` | string | unix time of the last completed consumer loop iteration. |
| `rbr:worker:starts` | counter | consumer process starts. Advances on every boot, including a crash-loop. |
| `rbr:admin:audit` | list | what `admin.py` PARSED and what it did, newest first. |

**In-flight recovery on boot is deliberate.** A consumer that starts moves every
entry in `rbr:inflight` back to the ready queue (`LMOVE rbr:inflight rbr:queue
LEFT RIGHT`, so it is the *next* job popped). That is the at-least-once
guarantee this queue offers, and it is why the order of the runbook steps is
load-bearing: restarting the consumer while the poison job is still in flight
hands it straight back.

<a id="deadletter-policy"></a>
## deadletter-policy

The dead-letter list is a **holding area, not a bin.** Nothing drains it,
nothing expires it, and a job in it is a job a human owes somebody an answer
about. `admin.py quarantine` stamps `quarantine_reason` onto the job so the
next person can tell "poison, known" from "moved during an incident, unexplained".

Requeueing from dead-letter is deliberately not a one-flag operation. If the
underlying defect is unfixed, requeueing re-wedges the consumer, and the
operator who does it at 3am will be the one who gets paged again at 3:20.

<a id="who-to-page"></a>
## who-to-page

`platform-oncall` owns `rbr-worker` and the queue. Escalate to the owning
service team if `rbr:deadletter` grows by more than one job per incident: that
is no longer one poison message, it is a class of them, and the runbook below
does not cover it.

<a id="metrics"></a>
## metrics

Published by the consumer on `:7932/metrics`, Prometheus text format:

```
rbr_queue_depth
rbr_inflight_depth
rbr_deadletter_depth
rbr_jobs_processed_total
rbr_worker_heartbeat_seconds
rbr_worker_starts_total
```

The endpoint runs in its own thread on its own connection **on purpose**: while
the processing loop is wedged the endpoint still answers, so "the consumer is
stuck" and "the consumer is gone" are distinguishable from outside. A metrics
server sharing the wedged thread would collapse those two incidents into one
symptom, and the runbook's first step would be guessing.
