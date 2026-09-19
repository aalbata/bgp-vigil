"""Fetch RouteViews update archives and reduce them to per-minute counts.

Each session is a contiguous block of 15-minute MRT update files from one
RouteViews collector. A single pass over the files produces, for every
minute of the session, collector-wide counts (announcements, withdrawals,
announcements carrying an AS path not seen earlier in the session) and,
for every monitored origin AS, a set of origin-scoped counts.

Scoped activity for origin O counts announcements whose AS path
originates at O plus withdrawals of prefixes previously seen (in this
session) with origin O. The per-origin columns are

    scoped_O    announcements originated by O plus withdrawals of O's
                learned prefixes (the statistic monitored in the paper)
    a_O         the announcement part of scoped_O
    w_O         the withdrawal part of scoped_O
    pfx_O       distinct prefixes touched by scoped_O updates that minute
    peers_O     distinct collector peers reporting scoped_O updates
    newpath_O   announcements originated by O whose AS path had not been
                seen for O earlier in the session
    ochg_O      announcements of a prefix learned with origin O that now
                carry a different origin

MRT files are parsed with pybgpkit-parser. Counts are cached as CSV; raw
MRT files can be deleted afterwards.

Usage:
    python src/pipeline.py DATA_DIR [--collector NAME] [--sessions A B ...]
                           [--workers N] [--force] [--fetch-only]
"""

import argparse
import calendar
import csv
import os
import sys
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sessions import ORIGINS, SESSIONS, LINX_SESSIONS  # noqa: E402

COLLECTORS = {
    "route-views2": "http://archive.routeviews.org/bgpdata",
    "route-views.linx": "http://archive.routeviews.org/route-views.linx/bgpdata",
}


def session_files(date, start_hour, hours):
    """(date 'YYYYMMDD', start hour, #hours) -> list of archive file names."""
    names = []
    for h in range(start_hour, start_hour + hours):
        for m in (0, 15, 30, 45):
            names.append(f"updates.{date}.{h:02d}{m:02d}.bz2")
    return names


def fetch(url, dest, retries=3):
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return dest
    tmp = dest + ".part"
    for attempt in range(retries):
        try:
            urllib.request.urlretrieve(url, tmp)
            os.replace(tmp, dest)
            return dest
        except Exception as e:  # network hiccup: retry after a pause
            if attempt == retries - 1:
                raise
            time.sleep(5 * (attempt + 1))
    return dest


def fetch_session(collector, date, start_hour, hours, raw_dir):
    base = COLLECTORS[collector]
    ym = f"{date[:4]}.{date[4:6]}"
    os.makedirs(raw_dir, exist_ok=True)
    files = []
    for name in session_files(date, start_hour, hours):
        dest = os.path.join(raw_dir, name)
        try:
            files.append(fetch(f"{base}/{ym}/UPDATES/{name}", dest))
        except Exception as e:
            print(f"  missing {name}: {e}", file=sys.stderr)
    return files


def count_session(collector, date, start_hour, hours, raw_dir, out_csv,
                  origins=ORIGINS, force=False):
    """Stream all session files through the parser once; write the CSV."""
    if os.path.exists(out_csv) and not force:
        return out_csv
    from pybgpkit_parser import Parser

    files = fetch_session(collector, date, start_hour, hours, raw_dir)
    if not files:
        raise RuntimeError(f"no MRT files available for {out_csv}")

    ann = defaultdict(int)
    wdr = defaultdict(int)
    novel = defaultdict(int)
    paths_all = set()
    scope = set(origins)
    a = {o: defaultdict(int) for o in origins}
    w = {o: defaultdict(int) for o in origins}
    pfx = {o: defaultdict(set) for o in origins}
    peers = {o: defaultdict(set) for o in origins}
    newpath = {o: defaultdict(int) for o in origins}
    ochg = {o: defaultdict(int) for o in origins}
    learned = {o: set() for o in origins}
    paths_seen = {o: set() for o in origins}
    owners = {}   # prefix -> set of monitored origins seen announcing it

    parsed = 0
    for f in files:
        for e in Parser(url=f):
            parsed += 1
            minute = int(e.timestamp // 60) * 60
            typ = e.elem_type
            prefix = e.prefix
            if typ == "A":
                ann[minute] += 1
                path = e.as_path or ""
                if path not in paths_all:
                    paths_all.add(path)
                    novel[minute] += 1
                origin = path.rsplit(" ", 1)[-1] if path else ""
                own = owners.get(prefix)
                if own:
                    for o in own:
                        if o != origin:
                            ochg[o][minute] += 1
                if origin in scope:
                    a[origin][minute] += 1
                    pfx[origin][minute].add(prefix)
                    peers[origin][minute].add(e.peer_ip)
                    learned[origin].add(prefix)
                    if path not in paths_seen[origin]:
                        paths_seen[origin].add(path)
                        newpath[origin][minute] += 1
                    if own is None:
                        owners[prefix] = {origin}
                    else:
                        own.add(origin)
            elif typ == "W":
                wdr[minute] += 1
                for o in origins:
                    if prefix in learned[o]:
                        w[o][minute] += 1
                        pfx[o][minute].add(prefix)
                        peers[o][minute].add(e.peer_ip)

    if parsed == 0:
        raise RuntimeError(f"parser produced no elements for {out_csv}")

    day0 = calendar.timegm((int(date[:4]), int(date[4:6]), int(date[6:8]), 0, 0, 0))
    minutes = [day0 + start_hour * 3600 + 60 * i for i in range(hours * 60)]
    header = ["minute_utc", "ann", "wdr", "novel"]
    for o in origins:
        header += [f"scoped_{o}", f"a_{o}", f"w_{o}", f"pfx_{o}", f"peers_{o}",
                   f"newpath_{o}", f"ochg_{o}"]
    tmp = out_csv + ".tmp"
    with open(tmp, "w", newline="") as fh:
        wr = csv.writer(fh)
        wr.writerow(header)
        for m in minutes:
            row = [m, ann.get(m, 0), wdr.get(m, 0), novel.get(m, 0)]
            for o in origins:
                row += [a[o].get(m, 0) + w[o].get(m, 0), a[o].get(m, 0), w[o].get(m, 0),
                        len(pfx[o].get(m, ())), len(peers[o].get(m, ())),
                        newpath[o].get(m, 0), ochg[o].get(m, 0)]
            wr.writerow(row)
    os.replace(tmp, out_csv)
    return out_csv


def _job(args):
    collector, name, date, h0, hrs, data_dir, force, fetch_only = args
    raw_dir = os.path.join(data_dir, "raw", collector, name)
    out_csv = os.path.join(data_dir, collector, f"counts_{name}.csv")
    os.makedirs(os.path.dirname(out_csv), exist_ok=True)
    t0 = time.time()
    if fetch_only:
        n = len(fetch_session(collector, date, h0, hrs, raw_dir))
        return f"[{collector}/{name}] fetched {n} files in {time.time() - t0:.0f}s"
    count_session(collector, date, h0, hrs, raw_dir, out_csv, force=force)
    return f"[{collector}/{name}] -> {out_csv} in {time.time() - t0:.0f}s"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("data_dir")
    ap.add_argument("--collector", default="route-views2", choices=list(COLLECTORS))
    ap.add_argument("--sessions", nargs="*", default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--fetch-only", action="store_true")
    args = ap.parse_args()

    names = args.sessions
    if names is None:
        names = LINX_SESSIONS if args.collector == "route-views.linx" else list(SESSIONS)
    jobs = [(args.collector, n, *SESSIONS[n], args.data_dir, args.force, args.fetch_only)
            for n in names]
    if args.workers <= 1:
        for j in jobs:
            print(_job(j), flush=True)
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(_job, j) for j in jobs]
            for fut in as_completed(futs):
                print(fut.result(), flush=True)
    print("all sessions done")


if __name__ == "__main__":
    main()
