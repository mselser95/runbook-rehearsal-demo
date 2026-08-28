#!/usr/bin/env python3
"""Do the runbook's citations RESOLVE?

`dimensions.md` §10 ends its inventory with a Row line that already asks this:
"runbooks tested or stale". The framework's own probe answers half of it --
`runbook-citations-resolve` in `verify-standard.sh` checks that metric series
named in `docs/RUNBOOK.md` exist in the emitted-metrics manifest. This is the
same question asked of a runbook's WHOLE citation set, and asked of the LIVE
service rather than of a manifest, because a manifest is another document that
can be as stale as the runbook.

  metric  -> the series must be present in a scrape of the running service
  doc     -> path#anchor: the file must exist AND declare that anchor

Exit 0 everything resolves / 1 something does not / 2 nothing was checked.
The third code is not decoration: a runbook with an empty `cites` list and a
runbook whose every citation resolves are the same green under any check that
only counts failures, and the first one is the one that has never been read.
"""

import argparse
import json
import os
import re
import sys

try:
    import yaml
except ImportError:
    sys.stderr.write("PyYAML is required to read the runbook\n")
    sys.exit(2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runbook", required=True)
    ap.add_argument("--doc-root", required=True,
                    help="paths in doc citations are resolved against this")
    ap.add_argument("--series-file", required=True,
                    help="one metric series name per line, scraped from the "
                         "RUNNING service")
    ap.add_argument("--json-out", default=None)
    a = ap.parse_args()

    rb = yaml.safe_load(open(a.runbook, "rb").read())
    cites = rb.get("cites") or []

    if not os.path.exists(a.series_file):
        sys.stderr.write("no scrape to check against (%s); NOTHING was "
                         "checked\n" % a.series_file)
        return 2
    with open(a.series_file) as fh:
        series = {l.strip() for l in fh if l.strip()}
    if not series:
        sys.stderr.write("the scrape is EMPTY; a citation check against zero "
                         "series would resolve nothing and report nothing\n")
        return 2

    if not cites:
        sys.stderr.write("the runbook cites NOTHING -- nothing-checked is not "
                         "everything-resolves\n")
        return 2

    results, bad = [], 0
    for c in cites:
        kind, cid = c.get("kind"), c.get("id")
        ok, detail = False, ""
        if kind == "metric":
            ok = cid in series
            detail = ("present in the live scrape" if ok
                      else "the running service publishes no such series "
                           "(%d series scraped)" % len(series))
        elif kind == "doc":
            path, _, anchor = (cid or "").partition("#")
            full = os.path.join(a.doc_root, path)
            if not os.path.exists(full):
                detail = "file does not exist: %s" % full
            else:
                body = open(full, encoding="utf-8").read()
                if not anchor:
                    ok, detail = True, "file exists"
                elif re.search(r'id\s*=\s*"%s"' % re.escape(anchor), body):
                    ok, detail = True, "anchor declared in %s" % path
                else:
                    detail = "%s exists but declares no anchor %r" % (path, anchor)
        else:
            detail = "unknown citation kind %r -- unresolvable by construction" % kind
        if not ok:
            bad += 1
        results.append({"kind": kind, "id": cid, "resolves": ok, "detail": detail})

    for r in results:
        print("  %-7s %-46s %s   %s"
              % (r["kind"], r["id"], "OK  " if r["resolves"] else "DEAD", r["detail"]))
    print("  %d citations checked, %d dead" % (len(results), bad))

    if a.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(a.json_out)), exist_ok=True)
        with open(a.json_out, "w") as fh:
            json.dump({"checked": len(results), "dead": bad, "results": results},
                      fh, indent=2, sort_keys=True)
            fh.write("\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
