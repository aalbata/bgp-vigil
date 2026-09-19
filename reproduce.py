"""Reproduce every number and figure in the letter.

Default (fast) path: uses the per-minute CSVs shipped in data/, runs the
experiment suite and rebuilds the figures. The alarm audit and the per-peer
breakdown need the raw MRT files; they are re-run only when data/raw/ is
present, otherwise the shipped results/alarm_audit.json and
results/linx_leak_peers.json are kept.

    python reproduce.py

Full path: downloads the MRT update archives for every session from
archive.routeviews.org (about 3.8 GB), rebuilds the per-minute CSVs in a
temporary directory, and replaces the shipped CSVs only after every
session has been rebuilt. Then runs the experiments, the audit, the
per-peer breakdown, and the figures.

    python reproduce.py --full
"""

import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
DATA = os.path.join(HERE, "data")
RES = os.path.join(HERE, "results")
FIG = os.path.join(HERE, "figures")
COLLECTORS = ["route-views2", "route-views.linx"]


def run(cmd, cwd=HERE):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def full_rebuild():
    sys.path.insert(0, SRC)
    from sessions import SESSIONS, LINX_SESSIONS

    tmp = os.path.join(DATA, "_rebuild")
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    expected = {"route-views2": list(SESSIONS), "route-views.linx": LINX_SESSIONS}
    for coll in COLLECTORS:
        run([sys.executable, os.path.join(SRC, "pipeline.py"), tmp,
             "--collector", coll, "--workers", "4"])
        for name in expected[coll]:
            path = os.path.join(tmp, coll, f"counts_{name}.csv")
            if not os.path.exists(path) or os.path.getsize(path) == 0:
                raise RuntimeError(f"rebuild produced no CSV for {coll}/{name}; shipped data kept")
    for coll in COLLECTORS:
        os.makedirs(os.path.join(DATA, coll), exist_ok=True)
        for name in expected[coll]:
            os.replace(os.path.join(tmp, coll, f"counts_{name}.csv"),
                       os.path.join(DATA, coll, f"counts_{name}.csv"))
    raw_dst = os.path.join(DATA, "raw")
    if os.path.exists(raw_dst):
        shutil.rmtree(raw_dst)
    shutil.move(os.path.join(tmp, "raw"), raw_dst)
    shutil.rmtree(tmp)
    print("Full rebuild completed; shipped CSVs replaced.", flush=True)


def main():
    os.makedirs(RES, exist_ok=True)
    os.makedirs(FIG, exist_ok=True)
    if "--full" in sys.argv:
        full_rebuild()
    results = os.path.join(RES, "results.json")
    run([sys.executable, os.path.join(SRC, "run_experiments.py"), results])
    raw = os.path.join(DATA, "raw")
    if os.path.isdir(raw) and any(os.scandir(raw)):
        run([sys.executable, os.path.join(SRC, "audit_alarms.py"), results, DATA,
             os.path.join(RES, "alarm_audit.json")])
        run([sys.executable, os.path.join(SRC, "peer_breakdown.py"), "route-views.linx",
             "leak2019", "13335", DATA, os.path.join(RES, "linx_leak_peers.json")])
    else:
        print("data/raw/ absent: keeping the shipped results/alarm_audit.json and "
              "results/linx_leak_peers.json", flush=True)
    run([sys.executable, os.path.join(SRC, "make_figures.py"), results, FIG])
    print("\nAll results in results/, figures in figures/.")


if __name__ == "__main__":
    main()
