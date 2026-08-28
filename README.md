# runbook-rehearsal-demo

**A runbook is a CLAIM that a procedure works, and it decays silently. The
command changes, the flag is renamed, the container gets a new name, the service
is gone — and none of that produces a failing build, a red check, or a
notification. It produces a document that is still perfectly readable and no
longer true.**

Nothing else in a repository fails this quietly. A renamed function breaks a
compile. A renamed column breaks a migration. A renamed *flag inside a runbook*
breaks nothing at all, until 3am, and then it breaks for the person with the
least context and the least sleep — who now has to debug the procedure and the
incident at the same time.

`tier-policy.yaml` says:

```yaml
  runbooks: { required: true, exercise_cadence: quarterly }
```

and nothing in this framework exercises anything.

This repository makes that executable, in about five minutes, on `docker` alone.
A queue, a consumer with a real failure mode, and a runbook written as
**executable steps** — each one a command *plus an assertion of what the system
must look like afterwards*. A rehearsal harness induces the failure, runs the
runbook step by step, asserts each postcondition, and reports which steps
worked, which are stale, and how old the last successful rehearsal is. Then a
flag the runbook uses is **renamed**, and the rehearsal catches it, names the
step, and prints the exact command that no longer works.

```
./run-demo.sh          # the validated run; exits 0, ~5 minutes
./teardown.sh          # removes 3 containers and 1 network, and COUNTS survivors
```

**No kubernetes. No cloud. No paid service.** Three pinned containers and a YAML
file with postconditions in it.

---

## The source

> Beyer, B., Jones, C., Petoff, J. & Murphy, N.R. (eds.), **"Site Reliability
> Engineering: How Google Runs Production Systems."** O'Reilly Media, 2016.
> ISBN 978-1-491-92912-4. Chapters 11 ("Being On-Call") and 14 ("Managing
> Incidents") on operational documentation and the on-call role.

**Cited honestly: there is no empirical result here, and this demo does not
pretend otherwise.** SRE argues from practice that on-call engineers need
recorded, pre-agreed procedures rather than improvisation, and reports a
substantial improvement in mean time to repair from playbook use — as Google's
own operational experience, not as a controlled study. This repository neither
reproduces that nor relies on it, and quotes no figure from it. What the demo
shows is mechanical and local: *this* procedure, *this* decay, *this* detector.

The second source is this framework's own:

> `_shared/dimensions.md` **§10 — "Deployability and operability"**, whose
> inventory already names runbooks and whose Row line already asks the question:
>
> > *Row: canary analysis automated or manual, rollback rehearsed or assumed,
> > **runbooks tested or stale**.*

That Row line has been in the file the whole time. This demo is the half of it
that nothing answers.

---

## What is already checked, and what is not

Measured on every run (step `3/13`), against `_shared/probes/verify-standard.sh`
at sha256 `7337af82539e8cfebdeb3e186573539785b46357a3e8c3115ccafe81efd5b38b`:

| | |
|---|---|
| distinct rows in the standard probe | **59** |
| `runbook-citations-resolve` | **present** (the name appears 5 times in the file) — it checks that metric series named in `docs/RUNBOOK.md` exist in the emitted-metrics manifest |
| `grep -ci rehears` over the probe | **0** |
| `grep -ci exercise_cadence` over the probe | **0** |

So **half** of §10's Row line is enforced — do the citations resolve — and the
other half, *is the runbook tested or stale*, is enforced by nothing. The policy
key `exercise_cadence: quarterly` is a cadence for an exercise that has no
artifact, no probe row, and no way to be late.

The demo cashes both halves: it generalises the citation check to a runbook's
whole citation set and points it at the **live service** instead of a manifest
(a manifest is another document, and it can be as stale as the runbook), and it
supplies the missing exercise.

---

## What actually runs

**The service.** Three containers on one docker network, all `rbr-` prefixed and
pinned by digest:

- `rbr-redis` — a reliable work queue: `rbr:queue` (ready), `rbr:inflight`
  (claimed, not completed), `rbr:deadletter` (quarantined).
- `rbr-worker` — the consumer. `BRPOPLPUSH rbr:queue rbr:inflight`, the
  at-least-once shape. **On boot it moves everything left in `rbr:inflight` back
  to the ready queue** — that is what a reliable queue does with work whose
  consumer died, and it is why the runbook's step *order* is a claim that can be
  wrong. It publishes six Prometheus series on `:7932/metrics`, from **its own
  thread on its own connection**, so that while the processing loop is wedged the
  endpoint still answers and "stuck" is distinguishable from "gone".
- `rbr-producer` — one job per second, forever. Without it a wedged consumer
  leaves the queue at zero and the incident is invisible.

**The failure mode is real, not simulated in the harness.** A job with
`op: stall` wedges the processing loop. While wedged, three things are true and
are read from the service: the heartbeat stops advancing, `rbr:processed` stops
advancing, and `rbr:queue` climbs.

**The runbook** (`runbook/queue-wedged.yaml`) has five steps. Each is an
`intent` (what a human needs), a `command` (the claim that decays), a
`postcondition` (`probe` + `expect`, observed from the service, polled to a
deadline), an `interface` probe (how to ask the tool what arguments it actually
accepts), and `cites` (metrics and doc anchors).

**The operator CLI** (`admin.py`) has two deliberate properties, and they are
the reason the demo can ask *which mechanism acted*:

1. **Its parser ignores flags it does not know.** This is not a strawman.
   `argparse` would exit 2 on a renamed flag — the *easy* failure, which any
   rehearsal catches. The interesting decay keeps exiting 0, and every internal
   tool written with a `for a in argv` loop, plus every shell wrapper ever
   written around one, behaves exactly like this.
2. **It publishes its own interface** (`admin.py flags quarantine`) **and an
   audit of what it parsed** (`admin.py audit`), both derived from the same table
   the parser uses. These are the two *direct observations* that make a failed
   step attributable.

---

## Run it

**Prerequisites.** `docker`, `python3` with PyYAML, `curl`, `shasum`, `lsof`.
The service code itself uses **no third-party packages at all** — the Redis
protocol is ten lines of `socket` in `service/resp.py`, because every dependency
is a pin to maintain and a fetch to fail on a clean clone.

**One more, and it is a hard one:** step `3/13` measures the framework's own
files — `_shared/tier-policy.yaml`, `_shared/dimensions.md` and
`_shared/probes/verify-standard.sh` — and expects them at
`~/dev/personal/production-skills/`. Without them the run **stops** rather than
skipping the step. That is deliberate: step 3 is where the demo claims a policy
key is enforced by nothing, and a run that could not read the policy has no
business making that claim. A "skipped, framework not found" line would be the
exact shape this repository exists to name.

```bash
./run-demo.sh                                   # exits 0
RBR_CONTROL=no-breakage        ./run-demo.sh    # exits 1 — the self-check
RBR_CONTROL=no-postconditions  ./run-demo.sh    # exits 1 — THE central one
RBR_CONTROL=dead-citation      ./run-demo.sh    # exits 1 — §10's own question
RBR_CONTROL=self-healing       ./run-demo.sh    # exits 1 — PROMOTED
RBR_CONTROL=stale-record       ./run-demo.sh    # exits 1 — fresh, wrong subject
RBR_CONTROL=decay-undetected   ./run-demo.sh    # exits 1 — the success assertion
./teardown.sh                                   # removes everything, counts survivors
RBR_PLANT=1 ./teardown.sh                       # mutation-tests the teardown itself
```

Everything is `rbr-` prefixed: containers `rbr-redis` / `rbr-worker` /
`rbr-producer`, network `rbr-net`, scratch directory `work/`. Published ports are
**7931–7932**, bound to `127.0.0.1` only, and preflight *refuses to start* on a
busy port rather than binding whatever is free. `teardown.sh` removes **three
containers and one network, by name** — never `docker system prune`, never
`docker network prune`, never `docker rm -f $(docker ps -aq)`.

---

## What you should see, and what each line proves

| Step / line | What it proves |
|---|---|
| `1/13` `ports 7931-7932 free; 0 rbr-* containers and 0 rbr-* networks present; 36 other container(s) on this daemon, none of them touched` | Ownership. Adopting a leftover container would make the run a report about code that is not in this repo; reaching past the `rbr-` prefix would be a worse outage than the thing being cleaned. |
| `1/13` `redis:7.4.2 sha256:fbdbaea4…` / `python:3.12.9-slim-bookworm sha256:48a11b7b…` | Every timing below is a measurement of **one** redis and **one** python under one kernel. `tier-policy.yaml`'s `gate_tooling_pinned: immutable_identifier` — a tag is a label its owner can move. |
| `2/13` `healthy baseline over 6s: processed_delta=6 (>0) heartbeat_age=0.1s (<3) queue=0` | **The detector calibrated on a known-good case, first.** A "no findings" from an instrument that has never been shown to find anything is silence. This is the direction where the answer is known before it is asked. |
| `3/13` `59 distinct rows; 'runbook-citations-resolve' appears 5 times` / `grep -ci rehears -> 0` | The gap, measured rather than asserted. Half of §10's Row line is enforced; the other half is not. The run also fails outright if the policy key or the Row line has moved — a claim about somebody else's file that nothing re-checks is the same defect this demo is about. |
| `4/13` `11/11 as expected, 0 mismatches` | The **verdict classifier** on eleven cases whose answers are known before it is run — including `obs-11`, where a flag is missing from the tool's interface and the step *still worked*, which must NOT be reported as a failure. A detector that cries wolf gets widened until it is gone. |
| `4/13` `zero cases exits 2, not 0` | Zero-inputs and zero-findings get **different exit codes**. Otherwise a broken glob is a green rehearsal. |
| `5/13` `7 citations checked, 0 dead` | §10's own Row question, asked of the runbook's whole citation set and answered against a **live scrape**, not a manifest. |
| `6/13` `LPUSH returned 1 -- that is the new list length` | Named explicitly because it is the trap: `LPUSH` returning a length is **acceptance of a submission**. It says nothing about the consumer having picked the job up. |
| `6/13` `heartbeat_age=8.77s processed_delta=0 over 4s queue_delta=4 inflight=1` | **The self-check.** Four direct observations *of the service*, polled to a deadline. Without this, the entire runbook would be rehearsed against a healthy system and five green steps would mean nothing. |
| `7/13` `after 65s with no procedure: heartbeat_age=74.04s processed_delta=0 queue=73 recovered_without_procedure=false` | **The null arm** — the answer to *"what would still pass if every assertion I wrote held?"*. Every step can reach its postcondition while the runbook causes nothing, if the failure heals on its own. This is the control that excludes it. |
| `8/13` `s1…s5` all `PASS`, `outcome: ALL-STEPS-PASSED`, `recovery took 18.9s` | The procedure works against the failure it documents, and the recovery is **inside** a 65-second window in which nothing recovered without it. |
| `8/13` `s4-restart  PASS-STALE-ARG  --time is not in the tool's accepted flags` | **Not planted.** `docker restart --time` was docker's flag; it is deprecated in favour of `--timeout`; it still works and prints a warning nobody reads. The harness found it in this demo's own runbook. A warning, not a failure — and the distinction is the whole point. |
| `9/13` `deployed flags now: --job --reason` | The decay: **one line** renamed in the deployed tool. Not a test, not a build, not a signal anywhere else. |
| `9/13` `s3-quarantine  STALE-COMMAND-SILENT … exit 0, postcondition unmet, and the tool does not accept --job-id (it accepts --job, --reason)` | Caught, with the **step named and the exact command printed**. Note the exit code: **0**. Nothing about that command's execution was wrong. |
| `10/13` `accepted: --job --reason` / `{"cmd":"quarantine","parsed":{"job":null,"reason":"poison-stall"},"result":{"quarantined":0}}` | **Which mechanism acted**, by two direct observations: the tool's own declared interface, and its audit of what it *parsed*. The reason landed; the job id did not. The argument was DROPPED, not refused. |
| `10/13` round 3: `s3-quarantine  INEFFECTIVE … every flag the command passes is accepted` | **The discrimination proved live, not asserted.** Same runbook, same step, same visible symptom (exit 0, postcondition unmet) — and the opposite cause, because the *service* changed where it writes. One says *fix the runbook*; the other says *fix the service*. Sending an operator to edit a document mid-incident is the harm this demo exists to name. |
| `11/13` round 1: all eight rows `PASS` / round 2: `runbook-rehearsal-outcome FAIL` | The reference gate reads **this run's own numbers**, written by this run, and it fails on the decayed round because that is what it is for. |
| `11/13` `21 fixtures, 0 mismatch(es)` | The row against twenty-one cases whose verdicts are known before it runs, including one `NA` (a ratified decline) and two that must be green. |
| `12/13` `35 cases, 0 unexpected verdicts / NON-VACUITY OK` | Each of the eight predicates removed on **byte-identical** inputs, in **both** directions: FLIP (its own fixture turns green) and NO-FLIP (fixtures failing for other reasons stay red). |

### Real output — the validated run

```
== 8/13  REHEARSE the runbook, step by step, asserting each postcondition
  step           verdict               evidence
  s1-confirm     PASS                  command ran and the postcondition held
  s2-identify    PASS                  command ran and the postcondition held
  s3-quarantine  PASS                  command ran and the postcondition held
  s4-restart     PASS-STALE-ARG        postcondition held, but --time is not in the tool's
                                       accepted flags -- the step worked DESPITE the runbook,
                                       and the next rename will not be so kind
                                       command: docker restart --time 5 rbr-worker
  s5-drain       PASS                  command ran and the postcondition held
  outcome: ALL-STEPS-PASSED   {"PASS": 4, "PASS-STALE-ARG": 1}
   recovery took 18.9s, inside a null arm of 65s that showed no recovery at all

== 9/13  DECAY: rename a flag the runbook uses, and rehearse again
   deployed flags now: --job --reason
  s3-quarantine  STALE-COMMAND-SILENT  exit 0, postcondition unmet, and the tool does not
                                       accept --job-id (it accepts --job, --reason) --
                                       the argument was DROPPED, silently
   caught. Step: s3-quarantine
   The exact command that no longer works:
     docker exec rbr-worker python3 /app/admin.py quarantine --job-id=job-poison-2 --reason=poison-stall
```

Full evidence is committed as `01-…` through `20-…`.

---

## Which mechanism acted

This is the question a rehearsal has to answer and almost none do. A step that
does not reach its postcondition has (at least) two causes with the **same
visible symptom**:

| | |
|---|---|
| **(A) the runbook is stale** | the command names a flag, a container or a subcommand that no longer exists → **fix the document** |
| **(B) the service is broken** | the command is exactly right and the system did not get to the state it should have → **fix the system** |

Both print `step s3-quarantine: FAILED`. Both wake the same person. Sending them
to the wrong one makes the incident longer, not shorter. So the classifier never
*guesses*: it discriminates by direct observation or it refuses.

The demo proves the discrimination **live, in one run, on the same step**:

| round | what was changed | exit | postcondition | flag manifest | audit | verdict |
|---|---|---|---|---|---|---|
| 2 | `admin.py` flag `--job-id` → `--job` | 0 | unmet | `--job --reason` — the runbook's `--job-id` is **absent** | `{"job":null,"reason":"poison-stall","quarantined":0}` | **STALE-COMMAND-SILENT** |
| 3 | `admin.py` writes to `rbr:deadletter:v2` | 0 | unmet | `--job-id --reason` — every flag **accepted** | `{"job_id":"job-poison-2","reason":"poison-stall","quarantined":1}` | **INEFFECTIVE** |

The audit is the second, independent observation, and it is the sharper one: in
round 2 the *reason* landed and the *job id* did not, which is an argument being
dropped; in round 3 the tool was told the right thing, **did** it, said so, and
the state the runbook checks did not change.

The full vocabulary, all nine verdicts of it, is at the top of
`scripts/classify.py`. Two of them are refusals: `UNDISCRIMINATED` (exit 0,
postcondition unmet, and no interface probe was declared — so A and B are
indistinguishable *here*, which is a finding about the runbook) and `UNCHECKED`
(the probe itself failed — there is no observation, so there is no verdict).

---

## The six controls, each executed, each exiting non-zero

A demo that cannot fail proves nothing. Each control runs the entire pipeline
and then refuses, naming what was **not** proven.

### `no-breakage` — the self-check

An ordinary job is injected instead of the poison one. The service never breaks.

```
   LPUSH returned 1 -- that is the new list length. It is ACCEPTANCE of a submission
   and says NOTHING about the consumer having picked it up.
   heartbeat_age=0.33s   processed_delta=4 over 4s   queue_delta=0   inflight=0

!! RBR_CONTROL=no-breakage: the job was accepted (LPUSH -> 1) and the service never
   broke -- heartbeat_age=0.33s, processed_delta=4. Rehearsing the runbook from here
   would have run five commands against a healthy system and reported five green steps.
   NOT PROVEN: nothing. That is the point.
```

The submission succeeded. That is what an async operation reports, and it is not
what the demo needs to know.

### `no-postconditions` — the central one

The same five commands, from `runbook/queue-wedged-prose.yaml`, with the
`postcondition:` blocks removed. This is what a wiki page becomes when somebody
scripts it and ticks the "runbooks are now executable" box.

```
  s1-look           PASS   naive mode: no postcondition; judged on exit status alone
  s2-look-inflight  PASS   naive mode: no postcondition; judged on exit status alone
  s3-quarantine     PASS   naive mode: no postcondition; judged on exit status alone
  s4-restart        PASS   naive mode: no postcondition; judged on exit status alone
  s5-done           PASS   naive mode: no postcondition; judged on exit status alone
  outcome: ALL-STEPS-PASSED   {"PASS": 5}
   the harness reported: ALL-STEPS-PASSED  (exit 0)
   the SERVICE, at that same moment: heartbeat_age=12.57s  processed_delta=0 over 6s  queue=93

!! RBR_CONTROL=no-postconditions: five commands, five exit codes of 0, ALL-STEPS-PASSED
   -- and the consumer is still wedged. Every command in this runbook is CORRECT.
   NOT PROVEN: that the commands are wrong; they are not, and that is what makes this
   the shape that survives review.
```

**Every command is right.** The defect is that not one of them asserts anything
about the system, and a step that cannot fail cannot pass either.

### `dead-citation` — §10's own question, shown failing

The `#who-to-page` anchor is removed from `references.md` and the consumer stops
publishing `rbr_deadletter_depth`. Neither edit touches the runbook.

```
  metric  rbr_deadletter_depth              DEAD   the running service publishes no such series (5 series scraped)
  doc     runbook/references.md#who-to-page DEAD   references.md exists but declares no anchor 'who-to-page'
  7 citations checked, 2 dead

!! NOT PROVEN: that a runbook whose citations resolve is correct -- this control only
   shows the check is real.
```

### `self-healing` — PROMOTED, and not designed

This is the answer to *"what would still pass if every assertion I wrote held?"*
— and it changed the shape of the demo.

Every step of the runbook can reach its postcondition while the runbook does
**nothing**, if the failure heals on its own during the minute it takes to read
the procedure. The rehearsal would then be a measurement of *time passing*,
credited to a document, and every number in the evidence would be true.

The control turns on the consumer's poison timeout:

```
   after 65s with no procedure: heartbeat_age=0.79s  processed_delta=5  queue=0
                                recovered_without_procedure=true

!! RBR_CONTROL=self-healing: the system recovered WITHOUT the procedure after 65s.
   Every step of the runbook would now have reached its postcondition -- and the
   runbook would have caused none of it. NOT PROVEN: that the runbook works; that it
   does not; anything at all.
```

The repair is the **null arm** that the validated run now carries: the same
induced failure, the same elapsed wall-clock, no procedure at all, and the
observation that the system is still broken. Recovery after that point is
attributable to the procedure and not to the clock. Without it, nothing in this
repository could tell the difference — and the two runs would look identical.

### `stale-record` — fresh in time, about a different revision

The runbook is edited *after* it is rehearsed. One comment line, the kind nobody
re-rehearses for.

```
  runbook-rehearsal-fresh    PASS  last rehearsal 0 day(s) ago (cadence 92)
  runbook-rehearsal-subject  FAIL  the record rehearsed 13c4bba06879; the runbook in the
                                   tree is ddcac2ef4148. Fresh in time, stale in content

!! `exercise_cadence: quarterly` is satisfied; the runbook is not exercised.
   NOT PROVEN: that the edit MATTERED. It was a comment. A content hash cannot tell a
   comment from a renamed flag, and treating both as stale is the conservative
   direction, not the accurate one.
```

This is the one that gets past a date check, and it is the *normal* outcome of
editing a runbook — which is why `exercise_cadence` alone cannot be the gate.

### `decay-undetected` — the success assertion, shown load-bearing

`RBR_BLIND=1` replaces the classifier with `rc == 0 → PASS`, which is what a
rehearsal harness that trusts exit codes already is. Everything else is
identical: same decay, same induced failure, same runbook.

```
  s3-quarantine  PASS   RBR_BLIND=1: exit code only
  outcome: ALL-STEPS-PASSED   {"PASS": 5}

!! the flag was renamed, the quarantine step quarantined nothing, the consumer is
   still wedged -- and the rehearsal reported ALL-STEPS-PASSED.
   NOT PROVEN: that any OTHER weakening of the classifier would also be caught --
   one mutation was applied, not a family.
```

The mutation lives in the shipped file behind an env switch, not in a patch
nobody applied, because a mutation you have to reapply by hand is a claim.

---

## Three things this demo got wrong about itself

**1. `s5-drain` was left without an interface declaration**, and the first green
run classified it `UNDISCRIMINATED` under the flag decay — "a stale runbook and a
broken service are indistinguishable here" — about the one step where the answer
was obvious. The verdict was **correct** and the runbook was wrong. The honest
repair was to declare the interface, not to soften the classifier into calling
silence a pass. The comment recording that is in `runbook/queue-wedged.yaml`
where anyone editing the step will read it.

**2. `gate-non-vacuity.sh` reported every predicate as NOT LOAD-BEARING on its
first run**, and the finding was fictional. The cause was
`RBR_DISABLE_P"$k"=1 python3 …` — a prefix assignment must be a **literal
identifier at parse time**, so with the digit coming from a variable bash 5.3.15
sees a *command* named `RBR_DISABLE_P3=1` and exits 127. The gate was reporting
on 127s rather than on predicates: this repository's own subject, arriving in its
own tooling, a check whose command had rotted and which reported confidently.
The fix is `env "RBR_DISABLE_P$k=1" cmd`, and it is commented at the site.

**3. `docker restart --time` is deprecated** and the demo did not know it. The
runbook was written with `--time 5` from memory, docker 29.3.1 accepts it, prints
`Flag --time has been deprecated, use --timeout instead` to stderr where nothing
reads it, and does the right thing. The harness found it. It is **kept**, because
a real deprecated flag in real tooling is a better example than any plant, and
because the verdict it produces — `PASS-STALE-ARG`, a warning and not a failure —
is the distinction that stops the whole mechanism from crying wolf.

---

## Shell discipline, measured

The five shapes from `_shared/preamble.md` §4b, plus one this demo measured:

| shape | where |
|---|---|
| `bash -n` validates nothing | never used; every path in this repo is **executed**, including all six controls |
| a bare `grep` whose exit 1 is the passing case | `count_out` / `countf` in `run-demo.sh`, and every `grep -c … \|\| true` in `teardown.sh` — a zero count is the success case and would otherwise abort the script |
| `VAR=x cmd --file $VAR/f` expands before the assignment | variable substitution in `rehearse.py` happens **in Python**, before the shell sees the command string; a shell-level `JOB_ID=$(…) docker exec … --job-id=$JOB_ID` would quarantine an empty id while looking correct in the log |
| `pkill -x` exits 0 having killed nothing | no `pkill` anywhere; the teardown removes containers **by name** after capturing and matching the listing |
| `cmd \| grep -q p` reports FALSE exactly when it SUCCEEDS (SIGPIPE 141 under `pipefail`) | `teardown.sh` captures the listing into a variable and matches with `grep -cx`; never `docker ps -a \| grep -q` |
| an ASYNC operation reports acceptance, never execution | `LPUSH` returns a list length; `docker restart` returns when the daemon accepted; `docker exec` returns the tool's exit code. Every one of the three has an **effect** assertion polled to a deadline, and `6/13` prints the acceptance value next to the observation that supersedes it |
| **(the sixth, measured here)** a prefix assignment with a **computed name** is not an assignment | `RBR_DISABLE_P"$k"=1 cmd` → bash 5.3.15 and zsh 5.9 both report `command not found`, exit 127. Reproduced above; the fix is `env "NAME=$k" cmd` |

Exit codes are read from `$?` of a **direct invocation**, never through a pipe.

---

## What this does NOT prove

- **It does not prove the runbook is correct.** It proves the procedure reaches
  its stated postconditions against *one* induced failure. A runbook that is
  wrong about a failure mode nobody rehearsed is exactly as wrong afterwards.
- **One failure mode, one shape.** A consumer wedged on a poison message. No
  disk-full, no partial network failure, no cascading dependency, no
  slow-then-fast recovery, no incident with two causes. `queue-wedged.yaml` is
  the runbook for the incident it names and nothing else.
- **The decay is applied by this script, not by time.** A one-line `sed` on a
  deployed file stands in for eighteen months of ordinary refactoring. What is
  demonstrated is that the *detector* fires on that class of change, not that the
  class is common — no measurement of real runbook decay rates is made here or
  cited.
- **Deployment is a bind mount.** `work/app` is mounted into the containers, so
  "the deployed tool changed" is a file edit rather than an image rebuild and a
  rollout. That makes the decay cheap to demonstrate and makes this demo silent
  about anything that only goes wrong during a real deployment.
- **The interface probe is only as good as the tool's honesty.** `admin.py flags`
  and `docker restart --help` are derived from the real parsers, so they cannot
  drift here. A tool whose `--help` is hand-maintained would make
  `STALE-COMMAND-SILENT` and `INEFFECTIVE` swap places, and this demo has no way
  to detect that.
- **`flags_used` is a declaration, not an extraction.** The runbook says which
  flags a step passes; nothing parses the command string to check. A step whose
  declaration is wrong or empty gets `UNDISCRIMINATED` rather than a silent pass —
  the conservative direction — but the declaration is still authored by hand.
- **The content hash cannot tell a comment from a rename.** `stale-record` fails
  on a one-line comment, which is conservative and not accurate. A real
  implementation would want a semantic hash over commands, flags and
  postconditions; this one does not have it.
- **The null arm is one duration, on one machine.** 65 seconds excluded
  spontaneous recovery *here*. A failure that self-heals after four minutes would
  pass every control in this repository.
- **Nothing here is production.** No traffic, no blast radius, no abort path, no
  human. `dimensions.md` §10's operability inventory has eight other entries
  (promotion path, canary analysis, rollback rehearsal, migration discipline,
  alerts, SLOs, ownership, liability registries) and this demo touches one.
- **The reference row is a proposal, not a ratified row.** It is not in
  `verify-standard.sh`, it has run against twenty-one fixtures and two real runs,
  and it has never been pointed at somebody else's repository.
- **Timings are laptop timings.** Docker Desktop 29.3.1 on arm64. Recovery in
  ~20s, the null arm at 65s, the healthy heartbeat under a quarter-second. The
  *ratios* are the claim; the absolute numbers are not offered as characteristics
  of anything.

---

## How this becomes a production-skills gate

**The dimension.** `dimensions.md` **§10 — "Deployability and operability."** Its
inventory names runbooks; its Row line asks *"runbooks tested or stale"*. This
demo answers the second half of that line.

**The tier-policy key**, verbatim from `_shared/tier-policy.yaml` (line 758):

```yaml
  runbooks: { required: true, exercise_cadence: quarterly }
```

**There is a probe row for the citations half, and none for the exercise half.**
Measured 2026-08-28 against `_shared/probes/verify-standard.sh` at sha256
`7337af82539e8cfebdeb3e186573539785b46357a3e8c3115ccafe81efd5b38b`: the file
emits **59 distinct rows**; `runbook-citations-resolve` exists and checks that
metric series cited in `docs/RUNBOOK.md` appear in
`observability/emitted-metrics.yaml`; and `grep -ci rehears` and
`grep -ci exercise_cadence` both return **0**. So `exercise_cadence: quarterly`
is a cadence for an exercise that has no artifact and no way to be late.

**The REFERENCE row supplied here** is `scripts/runbook-rehearsal-row.py`, in
`verify-standard.sh`'s shape (named rows, PASS / FAIL / NA, exit 0 / 1 / 2),
reading **artifacts only** so it can run in CI without the service up. Eight
predicates:

| | predicate | rejects |
|---|---|---|
| P0 | `runbook-citations-resolve` | a deleted dashboard, a renamed metric, a tidied-away anchor; **and** a runbook that cites nothing, which resolves perfectly |
| P1 | `runbook-executable` | prose. A step with no postcondition cannot fail, so a rehearsal of it cannot succeed |
| P2 | `runbook-rehearsal-fresh` | `exercise_cadence: quarterly` with a rehearsal from eighteen months ago, or from never |
| P3 | `runbook-rehearsal-subject` | a record that is **fresh in time and about a different revision** — the one that gets past a date check |
| P4 | `runbook-rehearsal-selfcheck` | a rehearsal against a system that was never broken; a fault confirmed by the fact that it was *submitted*; a single confirming signal |
| P5 | `runbook-rehearsal-attribution` | a failure that healed on its own; a null arm shorter than the recovery it must exclude |
| P6 | `runbook-rehearsal-discriminated` | a record that says "step 3 failed" and cannot say whether the runbook or the service is wrong; a rehearsal run on exit codes |
| P7 | `runbook-rehearsal-outcome` | the runbook does not work — the gate fails, which is the entire point of running it |

An `NA` verdict exists and requires a **ratified decline**: an owner and an
unexpired date, the framework's `required_or_declined` shape. A decline with no
owner or an expired one is a FAIL, because that is a permanent silent exemption.

`scripts/gate-non-vacuity.sh` proves each predicate load-bearing on
byte-identical inputs, in both directions — **35 cases**, FLIP and NO-FLIP, plus
sixteen removals against two-fault fixtures that no single removal may launder.

**How it travels: [A] per repo.**

The mechanism is not separable from the service the way a partition harness is.
Every load-bearing part of this is local:

- **The runbook is the service's.** Nobody can write your failure modes for you,
  and nobody else can say what "recovered" means for your queue. That is P1.
- **The postconditions are the service's.** `o['inflight'] == 0 and
  o['deadletter'] >= DEAD_BASELINE + 1` is a statement about *these* keys in
  *this* store. The observer that produces `o` has to live where the service
  lives. That is P1 and P7.
- **The induced failure is the service's.** A poison message wedges *this*
  consumer. Somebody who knows the system has to choose a fault that reproduces
  the incident the runbook is about, and has to name the observations that
  confirm it. That is P4.
- **The citation targets are the service's** — its metrics, its dashboards, its
  docs. That is P0.

What is genuinely reusable across repos is small and is deliberately not claimed
as a [B]: the verdict vocabulary in `classify.py`, the `interface`-probe idea,
the null-arm requirement, and the row itself. Those are **~250 lines of
convention**, and a platform team that installed only them would have given
every service a way to record a rehearsal and no rehearsal to record.

This is the opposite of the split the framework usually finds, and it is worth
saying plainly: for consistency checking, the *mechanism* is org-wide and the
*declaration* is local. For runbook rehearsal, **both** are local. Runbooks are
the one artifact in this standard that cannot be centralised, because a runbook
is a claim about one system's failure modes made by the people who own them.
A central team can supply the harness and the gate. It cannot supply the claim,
and a gate installed without one passes on an empty `cites` list and a runbook
with no steps — which is why P0 and P1 both treat *nothing checked* as a FAIL
rather than as a green.

---

## Files

```
run-demo.sh                            13 numbered steps; RBR_CONTROL selects a control
teardown.sh                            removes 3 containers + 1 network by name; counts
                                       survivors; RBR_PLANT=1 mutation-tests the count
runbook/queue-wedged.yaml              THE RUNBOOK: 5 steps, each with a command, a
                                       postcondition, an interface probe and citations
runbook/queue-wedged-prose.yaml        the same 5 commands with no assertions -- the
                                       `no-postconditions` control
runbook/references.md                  the doc anchors the runbook cites
service/resp.py                        a RESP client in stdlib; no third-party packages
service/worker.py                      the consumer, its failure mode, and its metrics
service/producer.py                    constant load, so queue depth is a signal
service/admin.py                       the operator CLI: ignores unknown flags, publishes
                                       its own interface and an audit of what it parsed
scripts/observe.py                     the observer; snapshot and trend (a derivative)
scripts/rehearse.py                    the harness: command, postcondition, interface, timing
scripts/classify.py                    the 9-verdict classifier; RBR_BLIND=1 is the mutant
scripts/citations.py                   do the runbook's citations resolve, against a LIVE scrape
scripts/assemble-evidence.py           rehearsal + self-check + null arm -> the gate's input
scripts/runbook-rehearsal-row.py       the REFERENCE tier-policy row, 8 predicates
scripts/gate-non-vacuity.sh            35 cases proving each predicate load-bearing
fixtures/obs-*.json                    11 calibration observations with known verdicts
fixtures/case-*.json                   21 gate fixtures with known PASS/FAIL/NA
01-...20-....txt                       committed output from a real run of every path
```

---

*Property under test: a runbook is exercised against a failure that was confirmed
to have taken effect, with a control arm showing the system does not recover on
its own — or it is not exercised at all, and its decay is discovered by whoever
is least able to fix it.*
