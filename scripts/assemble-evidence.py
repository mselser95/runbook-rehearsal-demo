#!/usr/bin/env python3
"""Merge a rehearsal record with the self-check and the null arm into one
evidence artifact -- the thing the gate reads.

Kept separate from `rehearse.py` on purpose. The rehearsal knows what the
runbook did; it does NOT know whether the failure it was rehearsed against was
real, and it cannot know whether the system would have recovered without it.
Those two facts come from outside the procedure, which is exactly why a
rehearsal harness that writes its own verdict is the shape to avoid.
"""

import argparse
import json
import os
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rehearsal", required=True)
    ap.add_argument("--selfcheck", required=True)
    ap.add_argument("--null-arm", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    ev = json.load(open(a.rehearsal))
    ev["induced_failure"] = json.load(open(a.selfcheck))
    ev["null_arm"] = json.load(open(a.null_arm))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w") as fh:
        json.dump(ev, fh, indent=2, sort_keys=True)
        fh.write("\n")
    sys.stdout.write("%s\n" % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
