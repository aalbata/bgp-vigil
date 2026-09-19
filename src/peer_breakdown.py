"""Per-peer breakdown of origin-scoped announcements in one session.

Replays the raw MRT files of a session and reports, for one origin AS,
the share of its announcements contributed by each collector peer, the
per-minute number of announcements and distinct prefixes from the leading
peer, and the per-minute totals over all peers. Used for the second
collector's leak session in the letter.

Usage: python src/peer_breakdown.py COLLECTOR SESSION ORIGIN DATA_DIR OUT_JSON
"""

import json
import os
import sys
from collections import Counter, defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sessions import SESSIONS  # noqa: E402
from pipeline import session_files  # noqa: E402


def main(collector, session, origin, data_dir, out_path):
    from pybgpkit_parser import Parser
    date, h0, hrs = SESSIONS[session]
    raw = os.path.join(data_dir, "raw", collector, session)
    per_peer = Counter()
    per_min_total = defaultdict(int)
    per_min_peer = defaultdict(lambda: defaultdict(int))
    per_min_pfx_peer = defaultdict(lambda: defaultdict(set))
    per_min_pfx_all = defaultdict(set)
    for f in session_files(date, h0, hrs):
        path = os.path.join(raw, f)
        if not os.path.exists(path):
            continue
        for e in Parser(url=path):
            if e.elem_type != "A":
                continue
            ap = e.as_path or ""
            if (ap.rsplit(" ", 1)[-1] if ap else "") != origin:
                continue
            peer = f"AS{e.peer_asn}"
            minute = int(e.timestamp // 60) * 60
            per_peer[peer] += 1
            per_min_total[minute] += 1
            per_min_peer[peer][minute] += 1
            per_min_pfx_peer[peer][minute].add(e.prefix)
            per_min_pfx_all[minute].add(e.prefix)
    total = sum(per_peer.values())
    minutes = sorted(per_min_total)
    top = per_peer.most_common(1)[0][0] if per_peer else None
    top_ann = np.array([per_min_peer[top].get(m, 0) for m in minutes]) if top else np.array([])
    top_pfx = np.array([len(per_min_pfx_peer[top].get(m, ())) for m in minutes]) if top else np.array([])
    all_ann = np.array([per_min_total[m] for m in minutes])
    all_pfx = np.array([len(per_min_pfx_all[m]) for m in minutes])
    out = {
        "collector": collector, "session": session, "origin": origin,
        "total_announcements": total,
        "peer_shares": [{"peer": p, "announcements": n, "share": n / total}
                        for p, n in per_peer.most_common(10)],
        "top_peer": top,
        "top_peer_per_minute": {"announcements_median": float(np.median(top_ann)) if top else None,
                                "announcements_mean": float(top_ann.mean()) if top else None,
                                "distinct_prefixes_median": float(np.median(top_pfx)) if top else None,
                                "distinct_prefixes_mean": float(top_pfx.mean()) if top else None},
        "all_peers_per_minute": {"announcements_median": float(np.median(all_ann)),
                                 "announcements_mean": float(all_ann.mean()),
                                 "distinct_prefixes_median": float(np.median(all_pfx)),
                                 "distinct_prefixes_mean": float(all_pfx.mean())},
        "minutes_with_activity": len(minutes),
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    json.dump(out, open(out_path, "w"), indent=1)
    print(f"{collector} {session} AS{origin}: {total} announcements; top peer {top} "
          f"{100 * per_peer[top] / total:.1f}% share, median {out['top_peer_per_minute']['announcements_median']:.0f} "
          f"announcements and {out['top_peer_per_minute']['distinct_prefixes_median']:.0f} distinct prefixes per minute; "
          f"all peers median {out['all_peers_per_minute']['announcements_median']:.0f} announcements per minute")
    print("written", out_path)


if __name__ == "__main__":
    main(*sys.argv[1:6])
