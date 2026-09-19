"""VIGIL experiment suite. Writes results/results.json.

E1  Incident detection: alarms and delays on every incident session,
    origin-scoped monitors, 10 smoothing seeds, both collectors.
E2  Exchangeability control: ordinary-day streams randomly permuted (the
    null holds exactly); checks the 2*m*delta certificate.
E3  Ordinary-day audit: alarms on every ordinary stream (all origins on all
    ordinary sessions), seed and day variability, per-origin dispersion, and
    the burst behind every seed-0 alarm.
E4  Baselines: CUSUM / EWMA / z-score / Isolation Forest / autoencoder,
    each calibrated on the ordinary days of the other periods to VIGIL's
    ordinary-day alarm budget and evaluated on the held-out period; plus the
    full operating curve of each detector for the trade-off figure.
E5  Distinct-prefix variant of the monitored statistic.

Usage: python src/run_experiments.py results/results.json
"""

import csv
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sessions import ORIGINS, PERIODS, LINX_SESSIONS  # noqa: E402
from monitor import vigil, cusum, ewma, zscore  # noqa: E402
from learned import Scorer, alarms_from_scores  # noqa: E402

DELTA = 1e-4
SEEDS = range(10)
WARMUP = 60
MONITORED = 240
RV2, LINX = "route-views2", "route-views.linx"
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")

_cache = {}


def path_of(collector, name):
    return os.path.join(DATA, collector, f"counts_{name}.csv")


def load(collector, name):
    key = (collector, name)
    if key not in _cache:
        rows = list(csv.DictReader(open(path_of(collector, name))))
        _cache[key] = {k: np.array([int(r[k]) for r in rows]) for k in rows[0]}
    return _cache[key]


def have(collector, name):
    return os.path.exists(path_of(collector, name))


def hhmm(d, i):
    t = int(d["minute_utc"][0]) + 60 * int(i)
    return f"{t % 86400 // 3600:02d}:{t % 3600 // 60:02d}"


def epoch_of(d, i):
    return int(d["minute_utc"][0]) + 60 * int(i)


def idx_of(d, hm):
    h, m = hm.split(":")
    base = int(d["minute_utc"][0]) % 86400 // 60
    return int(h) * 60 + int(m) - base


def delay_of(alarms, i_on):
    post = [a for a in alarms if a >= i_on]
    return int(post[0] - i_on) if post else None


def periods_ready():
    return {k: p for k, p in PERIODS.items()
            if have(RV2, p["incident"]) and len(p["ordinary"]) >= 3
            and all(have(RV2, s) for s in p["ordinary"])}


def ordinary_streams(collector, periods):
    out = []
    for key, p in periods.items():
        for s in p["ordinary"]:
            if collector == LINX and s not in LINX_SESSIONS:
                continue
            if not have(collector, s):
                continue
            for o in ORIGINS:
                out.append((key, s, o))
    return out


def burst_stats(xs, a):
    base = float(np.percentile(xs[WARMUP:max(WARMUP + 15, a - 15)], 95)) + 1.0
    w = xs[max(0, a - 12):a + 1]
    return {"burst_max": int(w.max()), "base_p95": base,
            "fold": float(w.max() / base), "burst_minutes": int((w > base).sum())}


def dispersion(xs_list):
    x = np.concatenate([xs[WARMUP:] for xs in xs_list])
    return {"median": float(np.median(x)), "p95": float(np.percentile(x, 95)),
            "p99": float(np.percentile(x, 99)), "max": int(x.max()),
            "zero_share": float((x == 0).mean()),
            "cv": float(x.std() / (x.mean() + 1e-9))}


def main(out_path):
    periods = periods_ready()
    R = {"delta": DELTA, "warmup": WARMUP, "monitored": MONITORED,
         "periods": {k: {kk: vv for kk, vv in p.items()} for k, p in periods.items()},
         "origins": ORIGINS}
    print(f"periods ready: {list(periods)}", flush=True)

    # ---------- E1: incidents ----------
    R["events"] = {}
    for key, p in periods.items():
        for coll in (RV2, LINX):
            if not have(coll, p["incident"]):
                continue
            d = load(coll, p["incident"])
            i_on = idx_of(d, p["onset"])
            ev = {"collector": coll, "session": p["incident"], "origin": p["origin"],
                  "onset": p["onset"], "onset_idx": i_on, "label": p["label"]}
            for variant, col in (("scoped", f"scoped_{p['origin']}"),
                                 ("pfx", f"pfx_{p['origin']}"),
                                 ("wdr", f"w_{p['origin']}")):
                delays, n_alarms, pre = [], [], []
                for s in SEEDS:
                    r = vigil(d[col], warmup=WARMUP, delta=DELTA, seed=s)
                    al = [a for a, _ in r["alarms"]]
                    delays.append(delay_of(al, i_on))
                    n_alarms.append(len(al))
                    if s == 0:
                        pre = [epoch_of(d, a) for a in al if a < i_on]
                        ev[f"alarm_times_seed0_{variant}"] = [hhmm(d, a) for a in al]
                det = [x for x in delays if x is not None]
                ev[variant] = {"delays": delays, "detected": len(det),
                               "delay_median": float(np.median(det)) if det else None,
                               "alarms_per_session": n_alarms}
                if variant == "scoped":
                    ev["pre_onset_alarms_seed0"] = pre
            R["events"][f"{key}|{coll}"] = ev
            print(f"E1 {key} {coll}: onset {p['onset']} idx {i_on}; scoped "
                  f"{ev['scoped']['detected']}/10 median {ev['scoped']['delay_median']}; "
                  f"pfx {ev['pfx']['detected']}/10 median {ev['pfx']['delay_median']}; "
                  f"seed0 alarms {ev['alarm_times_seed0_scoped']}", flush=True)

    # ---------- E2: exchangeability control ----------
    streams_rv2 = ordinary_streams(RV2, periods)
    n_perm = n_perm_alarm = 0
    for key, s, o in streams_rv2:
        d = load(RV2, s)
        for col in (f"scoped_{o}",):
            xs = d[col]
            for k in range(5):
                rng = np.random.RandomState(1000 + k)
                xp = xs.copy()
                rng.shuffle(xp)
                n_perm += 1
                if vigil(xp, warmup=WARMUP, delta=DELTA, seed=k)["alarms"]:
                    n_perm_alarm += 1
    for key, p in periods.items():
        for s in p["ordinary"]:
            xs = load(RV2, s)["novel"]
            for k in range(5):
                rng = np.random.RandomState(2000 + k)
                xp = xs.copy()
                rng.shuffle(xp)
                n_perm += 1
                if vigil(xp, warmup=WARMUP, delta=DELTA, seed=k)["alarms"]:
                    n_perm_alarm += 1
    R["perm_control"] = {"streams": n_perm, "with_alarm": n_perm_alarm,
                         "bound_per_stream": 2 * MONITORED * DELTA,
                         "expected_upper": 2 * MONITORED * DELTA * n_perm}
    print(f"E2 permuted control: {n_perm_alarm}/{n_perm} streams alarmed "
          f"(bound {2 * MONITORED * DELTA:.3f}/stream)", flush=True)

    # ---------- E3: ordinary-day audit ----------
    R["ordinary"] = {}
    for coll in (RV2, LINX):
        streams = ordinary_streams(coll, periods)
        if not streams:
            continue
        per_stream = {}
        items = []
        for key, s, o in streams:
            d = load(coll, s)
            xs = d[f"scoped_{o}"]
            counts, counts_pfx = [], []
            for seed in SEEDS:
                r = vigil(xs, warmup=WARMUP, delta=DELTA, seed=seed)
                counts.append(len(r["alarms"]))
                rp = vigil(d[f"pfx_{o}"], warmup=WARMUP, delta=DELTA, seed=seed)
                counts_pfx.append(len(rp["alarms"]))
                if seed == 0:
                    for a, kind in r["alarms"]:
                        it = {"collector": coll, "period": key, "session": s, "origin": o,
                              "minute": hhmm(d, a), "minute_epoch": epoch_of(d, a),
                              "kind": kind}
                        it.update(burst_stats(xs, a))
                        items.append(it)
            per_stream[f"{key}|{s}|{o}"] = {"alarms_by_seed": counts,
                                            "alarms_by_seed_pfx": counts_pfx}
        by_seed = [sum(v["alarms_by_seed"][i] for v in per_stream.values()) for i in SEEDS]
        by_seed_pfx = [sum(v["alarms_by_seed_pfx"][i] for v in per_stream.values()) for i in SEEDS]
        streams_alarm = [sum(1 for v in per_stream.values() if v["alarms_by_seed"][i]) for i in SEEDS]
        per_origin = {}
        for o in ORIGINS:
            keys = [k for k in per_stream if k.endswith(f"|{o}")]
            if not keys:
                continue
            per_session_mean = [float(np.mean(per_stream[k]["alarms_by_seed"])) for k in keys]
            per_session_pfx = [float(np.mean(per_stream[k]["alarms_by_seed_pfx"])) for k in keys]
            xs_list = [load(coll, k.split("|")[1])[f"scoped_{o}"] for k in keys]
            per_origin[o] = {
                "streams": len(keys),
                "alarms_per_stream_mean": float(np.mean(per_session_mean)),
                "alarms_per_stream_sd_days": float(np.std(per_session_mean, ddof=1)) if len(keys) > 1 else 0.0,
                "streams_with_alarm_share": float(np.mean([np.mean([c > 0 for c in per_stream[k]["alarms_by_seed"]]) for k in keys])),
                "alarms_per_stream_mean_pfx": float(np.mean(per_session_pfx)),
                "dispersion": dispersion(xs_list),
            }
        by_period = {}
        for key in periods:
            keys = [k for k in per_stream if k.startswith(f"{key}|")]
            if keys:
                by_period[key] = {"streams": len(keys),
                                  "alarms_mean_over_seeds": float(np.mean([sum(per_stream[k]["alarms_by_seed"][i] for k in keys) for i in SEEDS]))}
        R["ordinary"][coll] = {
            "streams": len(per_stream), "seed": 0,
            "alarms_by_seed": by_seed, "alarms_mean": float(np.mean(by_seed)),
            "alarms_sd_seeds": float(np.std(by_seed, ddof=1)),
            "streams_with_alarm_by_seed": streams_alarm,
            "alarms_by_seed_pfx": by_seed_pfx, "alarms_mean_pfx": float(np.mean(by_seed_pfx)),
            "per_origin": per_origin, "by_period": by_period,
            "per_stream": per_stream, "items_seed0": items,
        }
        folds = [it["fold"] for it in items]
        print(f"E3 {coll}: {len(per_stream)} ordinary streams; alarms by seed {by_seed} "
              f"(mean {np.mean(by_seed):.1f}); pfx variant mean {np.mean(by_seed_pfx):.1f}; "
              f"seed-0 items {len(items)}, fold median {np.median(folds) if folds else float('nan'):.1f}",
              flush=True)
        for o, v in per_origin.items():
            print(f"   AS{o}: {v['streams']} streams, {v['alarms_per_stream_mean']:.2f} alarms/stream "
                  f"(sd over days {v['alarms_per_stream_sd_days']:.2f}), p95 {v['dispersion']['p95']:.0f}, "
                  f"zero share {v['dispersion']['zero_share']:.2f}", flush=True)
    R["audit"] = {"items": R["ordinary"][RV2]["items_seed0"] + R["ordinary"].get(LINX, {}).get("items_seed0", []),
                  "seed": 0}

    # ---------- VIGIL at other values of delta (route-views2) ----------
    R["delta_sweep"] = {}
    for dlt in (1e-3, 1e-5):
        per_seed = [sum(len(vigil(load(RV2, s)[f"scoped_{o}"], warmup=WARMUP, delta=dlt, seed=seed)["alarms"])
                        for _, s, o in streams_rv2) for seed in SEEDS]
        med, n_all = [], 0
        for key, p in periods.items():
            d = load(RV2, p["incident"])
            i_on = idx_of(d, p["onset"])
            ds = [delay_of([a for a, _ in vigil(d[f"scoped_{p['origin']}"], warmup=WARMUP, delta=dlt, seed=s)["alarms"]], i_on)
                  for s in SEEDS]
            got = [x for x in ds if x is not None]
            med.append(float(np.median(got)) if got else None)
            n_all += int(len(got) == len(SEEDS))
        have_med = [m for m in med if m is not None]
        R["delta_sweep"][str(dlt)] = {
            "ordinary_alarms_mean": float(np.mean(per_seed)), "ordinary_alarms_by_seed": per_seed,
            "delays_median": med, "incidents_all_seeds": n_all,
            "mean_delay": float(np.mean(have_med)) if have_med else None}
        print(f"VIGIL delta={dlt}: ordinary alarms mean {np.mean(per_seed):.1f}; median delays {med}; "
              f"all-seed detections {n_all}/{len(periods)}", flush=True)

    # ---------- E4: baselines ----------
    grids = {
        "cusum": [("h", float(h)) for h in np.geomspace(2, 20000, 64)],
        "ewma": [("L", float(L)) for L in np.geomspace(2, 5000, 64)],
        "zscore": [("L", float(L)) for L in np.geomspace(3, 10000, 64)],
    }
    fns = {"cusum": lambda xs, h: cusum(xs, warmup=WARMUP, k=0.5, h=h),
           "ewma": lambda xs, L: ewma(xs, warmup=WARMUP, lam=0.2, L=L),
           "zscore": lambda xs, L: zscore(xs, warmup=WARMUP, L=L)}
    ordinary_keys = [(key, s, o) for key, s, o in streams_rv2]
    inc_keys = [(key, p["incident"], p["origin"]) for key, p in periods.items()]
    cls_alarms = {}   # (meth, gi) -> {(key,s,o): [alarm idx]}
    for meth, grid in grids.items():
        for gi, (_, val) in enumerate(grid):
            store = {}
            for key, s, o in ordinary_keys + inc_keys:
                store[(key, s, o)] = fns[meth](load(RV2, s)[f"scoped_{o}"], val)
            cls_alarms[(meth, gi)] = store
    vig_counts = {k: R["ordinary"][RV2]["per_stream"][f"{k[0]}|{k[1]}|{k[2]}"]["alarms_by_seed"]
                  for k in ordinary_keys}
    onset_idx = {key: idx_of(load(RV2, p["incident"]), p["onset"]) for key, p in periods.items()}

    # operating curves (all ordinary streams, all incidents)
    R["curves"] = {}
    for meth, grid in grids.items():
        pts = []
        for gi, (pname, val) in enumerate(grid):
            store = cls_alarms[(meth, gi)]
            tot = sum(len(store[k]) for k in ordinary_keys)
            delays = [delay_of(store[(key, p["incident"], p["origin"])], onset_idx[key]) for key, p in periods.items()]
            det = [x for x in delays if x is not None]
            pts.append({pname: val, "ordinary_alarms": tot, "delays": delays,
                        "detected": len(det), "mean_delay": float(np.mean(det)) if det else None})
        R["curves"][meth] = pts
    R["curves"]["vigil"] = {
        "ordinary_alarms_mean": R["ordinary"][RV2]["alarms_mean"],
        "delays_median": [R["events"][f"{key}|{RV2}"]["scoped"]["delay_median"] for key in periods],
        "mean_delay": float(np.mean([R["events"][f"{key}|{RV2}"]["scoped"]["delay_median"] for key in periods
                                     if R["events"][f"{key}|{RV2}"]["scoped"]["delay_median"] is not None]))}

    # leave-one-period-out calibration to VIGIL's budget
    R["calibrated"] = {}
    for meth, grid in grids.items():
        per_period = {}
        for key, p in periods.items():
            cal = [k for k in ordinary_keys if k[0] != key]
            budget = float(np.mean([sum(vig_counts[k][i] for k in cal) for i in SEEDS]))
            chosen = None
            for gi in range(len(grid)):
                tot = sum(len(cls_alarms[(meth, gi)][k]) for k in cal)
                if tot <= budget:
                    chosen = gi
                    break
            if chosen is None:
                chosen = len(grid) - 1
            store = cls_alarms[(meth, chosen)]
            test = [k for k in ordinary_keys if k[0] == key]
            per_period[key] = {
                "threshold": grid[chosen][1], "budget": budget,
                "cal_alarms": sum(len(store[k]) for k in cal),
                "test_alarms": sum(len(store[k]) for k in test),
                "test_streams": len(test),
                "delay": delay_of(store[(key, p["incident"], p["origin"])], onset_idx[key]),
            }
        delays = [v["delay"] for v in per_period.values()]
        det = [x for x in delays if x is not None]
        R["calibrated"][meth] = {
            "per_period": per_period,
            "ordinary_alarms": sum(v["test_alarms"] for v in per_period.values()),
            "delays": delays, "detected": len(det),
            "mean_delay": float(np.mean(det)) if det else None,
        }
        print(f"E4 {meth}: calibrated ordinary alarms {R['calibrated'][meth]['ordinary_alarms']} "
              f"(VIGIL mean {R['ordinary'][RV2]['alarms_mean']:.1f}); delays {delays}; "
              f"thresholds {[round(v['threshold'], 1) for v in per_period.values()]}", flush=True)

    # learned detectors, same protocol: train on the first two ordinary days
    # of each other period, calibrate the threshold on the remaining ordinary
    # days of those periods, evaluate on the held-out period
    quantiles = np.concatenate([np.linspace(0.5, 0.99, 50), np.linspace(0.991, 0.9999, 30)])
    for kind in ("iforest", "autoencoder"):
        per_period = {}
        curve_pts = []
        for key, p in periods.items():
            train, calib = [], []
            for q, pq in periods.items():
                if q == key:
                    continue
                for s in pq["ordinary"][:2]:
                    for o in ORIGINS:
                        train.append((q, s, o))
                for s in pq["ordinary"][2:]:
                    for o in ORIGINS:
                        calib.append((q, s, o))
            scorer = Scorer(kind, seed=0).fit([load(RV2, s)[f"scoped_{o}"] for _, s, o in train])
            cal_scores = {k: scorer.scores(load(RV2, k[1])[f"scoped_{k[2]}"]) for k in calib}
            budget = float(np.mean([sum(vig_counts[k][i] for k in calib) for i in SEEDS]))
            pooled = np.concatenate(list(cal_scores.values()))
            thr, cal_alarms = None, None
            for qv in quantiles:
                t = float(np.quantile(pooled, qv))
                tot = sum(len(alarms_from_scores(sc, t)) for sc in cal_scores.values())
                if tot <= budget:
                    thr, cal_alarms = t, tot
                    break
            if thr is None:
                thr = float(pooled.max()) + 1e-9
                cal_alarms = 0
            test = [k for k in ordinary_keys if k[0] == key]
            test_alarms = sum(len(alarms_from_scores(scorer.scores(load(RV2, s)[f"scoped_{o}"]), thr))
                              for _, s, o in test)
            inc_scores = scorer.scores(load(RV2, p["incident"])[f"scoped_{p['origin']}"])
            per_period[key] = {"threshold": thr, "budget": budget, "cal_alarms": cal_alarms,
                               "test_alarms": test_alarms, "test_streams": len(test),
                               "delay": delay_of(alarms_from_scores(inc_scores, thr), onset_idx[key])}
        delays = [v["delay"] for v in per_period.values()]
        det = [x for x in delays if x is not None]
        R["calibrated"][kind] = {"per_period": per_period,
                                 "ordinary_alarms": sum(v["test_alarms"] for v in per_period.values()),
                                 "delays": delays, "detected": len(det),
                                 "mean_delay": float(np.mean(det)) if det else None}
        print(f"E4 {kind}: calibrated ordinary alarms {R['calibrated'][kind]['ordinary_alarms']}; "
              f"delays {delays}", flush=True)
        # operating curve: one model trained on the first two ordinary days of
        # every period, thresholds swept over pooled ordinary-day scores
        train = [(q, s, o) for q, pq in periods.items() for s in pq["ordinary"][:2] for o in ORIGINS]
        scorer = Scorer(kind, seed=0).fit([load(RV2, s)[f"scoped_{o}"] for _, s, o in train])
        ord_scores = {k: scorer.scores(load(RV2, k[1])[f"scoped_{k[2]}"]) for k in ordinary_keys}
        inc_scores = {key: scorer.scores(load(RV2, p["incident"])[f"scoped_{p['origin']}"]) for key, p in periods.items()}
        pooled = np.concatenate(list(ord_scores.values()))
        for qv in quantiles:
            t = float(np.quantile(pooled, qv))
            tot = sum(len(alarms_from_scores(sc, t)) for sc in ord_scores.values())
            delays = [delay_of(alarms_from_scores(inc_scores[key], t), onset_idx[key]) for key in periods]
            det = [x for x in delays if x is not None]
            curve_pts.append({"quantile": float(qv), "threshold": t, "ordinary_alarms": tot,
                              "delays": delays, "detected": len(det),
                              "mean_delay": float(np.mean(det)) if det else None})
        R["curves"][kind] = curve_pts

    # ---------- traces for figures (seed 0, route-views2) ----------
    R["traces"] = {}
    for key, p in periods.items():
        d = load(RV2, p["incident"])
        r = vigil(d[f"scoped_{p['origin']}"], warmup=WARMUP, delta=DELTA, seed=0)
        R["traces"][key] = {"counts": d[f"scoped_{p['origin']}"].tolist(), "up": r["up"],
                            "alarms": [int(a) for a, _ in r["alarms"]],
                            "onset_idx": onset_idx[key], "t0": int(d["minute_utc"][0]),
                            "label": p["label"], "origin": p["origin"]}

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    json.dump(R, open(out_path, "w"))
    print("written", out_path)


if __name__ == "__main__":
    main(sys.argv[1])
