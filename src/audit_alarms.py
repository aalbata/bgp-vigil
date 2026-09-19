"""Trace every ordinary-day alarm back to the raw feed and classify it.

For each alarm listed in results/results.json (ordinary-day streams, seed 0,
plus pre-onset alarms in incident sessions) the script replays the session's
MRT files once, collects the origin-scoped updates in each alarm window (the
12 minutes before the alarm through 2 minutes after it), and reports

    n_a, n_w          announcements / withdrawals scoped to the origin
    n_pfx             distinct prefixes touched
    new_pfx           prefixes announced by the origin for the first time
                      in the session
    withdrawn_pfx     distinct prefixes withdrawn
    returned_pfx      withdrawn prefixes re-announced by the origin within
                      the window or the following 15 minutes
    n_paths, n_peers  distinct AS paths / collector peers involved
    upd_per_pfx       (n_a + n_w) / n_pfx

and assigns one of five classes:

    withdrawal-and-return   withdrawals are at least 20% of the updates and
                            at least half of the withdrawn prefixes return
    withdrawal              withdrawals are at least 20% of the updates and
                            most withdrawn prefixes do not return
    new-prefix              most announced prefixes were not seen before
    path-churn              repeated announcements of known prefixes with
                            few withdrawals
    silence                 no origin-scoped update in the window (a
                            silence-side alarm)

Usage: python src/audit_alarms.py results/results.json data results/alarm_audit.json
"""

import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sessions import SESSIONS  # noqa: E402
from pipeline import session_files  # noqa: E402

BEFORE, AFTER, RETURN_HORIZON = 12, 2, 15


def replay(collector, session, data_dir, windows):
    """Collect scoped elements inside each alarm window.

    windows: {origin: [alarm_minute_epoch, ...]}. Returns
    {(origin, epoch): {"A": [...], "W": [...]}}.
    """
    from pybgpkit_parser import Parser
    date, h0, hrs = SESSIONS[session]
    raw = os.path.join(data_dir, "raw", collector, session)
    files = [os.path.join(raw, f) for f in session_files(date, h0, hrs)]
    files = [f for f in files if os.path.exists(f)]
    spans = {}
    for o, epochs in windows.items():
        for a in epochs:
            spans[(o, a)] = (a - 60 * BEFORE, a + 60 * AFTER, a + 60 * (AFTER + RETURN_HORIZON))
    hi = max(s[2] for s in spans.values())
    origins = set(windows)
    learned = {o: set() for o in origins}
    rec = {k: {"A": [], "W": []} for k in spans}
    for f in files:
        for e in Parser(url=f):
            ts = e.timestamp
            if ts > hi + 60:
                break
            typ = e.elem_type
            prefix = e.prefix
            if typ == "A":
                path = e.as_path or ""
                origin = path.rsplit(" ", 1)[-1] if path else ""
                if origin not in origins:
                    continue
                first = prefix not in learned[origin]
                learned[origin].add(prefix)
                for a in windows[origin]:
                    w0, w1, w2 = spans[(origin, a)]
                    if w0 <= ts < w2:
                        rec[(origin, a)]["A"].append((ts, prefix, path, e.peer_ip, first, ts < w1))
            elif typ == "W":
                for o in origins:
                    if prefix not in learned[o]:
                        continue
                    for a in windows[o]:
                        w0, w1, w2 = spans[(o, a)]
                        if w0 <= ts < w1:
                            rec[(o, a)]["W"].append((ts, prefix, e.peer_ip))
    return rec


def classify(r):
    A_in = [x for x in r["A"] if x[5]]
    W = r["W"]
    n_a, n_w = len(A_in), len(W)
    pfx_a = {x[1] for x in A_in}
    pfx_w = {x[1] for x in W}
    new_pfx = {x[1] for x in A_in if x[4]}
    first_w = {}
    for ts, p, _ in W:
        first_w[p] = min(ts, first_w.get(p, ts))
    returned = {p for ts, p, _, _, _, _ in r["A"] if p in first_w and ts > first_w[p]}
    paths = {x[2] for x in A_in}
    peers = {x[3] for x in A_in} | {x[2] for x in W}
    n_pfx = len(pfx_a | pfx_w)
    tot = n_a + n_w
    w_share = n_w / tot if tot else 0.0
    new_share = len(new_pfx) / len(pfx_a) if pfx_a else 0.0
    ret_share = len(returned) / len(pfx_w) if pfx_w else 0.0
    if tot == 0:
        cls = "silence"
    elif w_share >= 0.2:
        cls = "withdrawal-and-return" if ret_share >= 0.5 else "withdrawal"
    elif new_share >= 0.5:
        cls = "new-prefix"
    else:
        cls = "path-churn"
    return {
        "n_a": n_a, "n_w": n_w, "n_pfx": n_pfx, "new_pfx": len(new_pfx),
        "withdrawn_pfx": len(pfx_w), "returned_pfx": len(returned),
        "n_paths": len(paths), "n_peers": len(peers),
        "upd_per_pfx": round(tot / n_pfx, 1) if n_pfx else 0.0,
        "w_share": round(w_share, 3), "new_share": round(new_share, 3),
        "return_share": round(ret_share, 3), "class": cls,
    }


def main(results_path, data_dir, out_path):
    R = json.load(open(results_path))
    items = []
    for it in R["audit"]["items"]:
        items.append((it["collector"], it["session"], it["origin"], it["minute_epoch"], "ordinary"))
    for key, ev in R["events"].items():
        for a in ev.get("pre_onset_alarms_seed0", []):
            items.append((ev["collector"], ev["session"], ev["origin"], a, "pre-onset"))
    groups = defaultdict(lambda: defaultdict(list))
    kinds = {}
    for coll, sess, origin, epoch, kind in items:
        if epoch not in groups[(coll, sess)][origin]:
            groups[(coll, sess)][origin].append(epoch)
        kinds[(coll, sess, origin, epoch)] = kind
    out = []
    for (coll, sess), windows in sorted(groups.items()):
        rec = replay(coll, sess, data_dir, windows)
        for origin, epochs in sorted(windows.items()):
            for a in sorted(epochs):
                row = {"collector": coll, "session": sess, "origin": origin,
                       "minute_epoch": a, "kind": kinds[(coll, sess, origin, a)]}
                row.update(classify(rec[(origin, a)]))
                out.append(row)
                print(f"{coll} {sess} AS{origin} {row['kind']:9s} {row['class']:22s} "
                      f"a={row['n_a']} w={row['n_w']} pfx={row['n_pfx']} new={row['new_pfx']} "
                      f"ret={row['returned_pfx']}/{row['withdrawn_pfx']} upd/pfx={row['upd_per_pfx']}",
                      flush=True)
    summary = defaultdict(int)
    for row in out:
        summary[(row["collector"], row["kind"], row["class"])] += 1
    json.dump({"items": out, "summary": {f"{c}|{k}|{cl}": v for (c, k, cl), v in summary.items()}},
              open(out_path, "w"), indent=1)
    print("summary:", dict(summary))
    print("written", out_path)


if __name__ == "__main__":
    main(*sys.argv[1:4])
