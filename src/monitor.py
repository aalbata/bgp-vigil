"""VIGIL: anytime-valid BGP monitoring with conformal e-CUSUM detectors.

Per-minute statistic x_t (scoped update activity or path novelty). The
smoothed online conformal p-value of x_t against the full session history
(Vovk et al., 2003) is

    p_t = ( #{i<=t : x_i > x_t} + u_t * #{i<=t : x_i = x_t} ) / t,
    u_t ~ U(0,1),

which is i.i.d. uniform under exchangeability, for any count
distribution. Each side (surge: p_t; silence: 1-p_t) feeds a betting
calibrator, a mixture of power calibrators

    e(p) = mean_k [ k p^(k-1) ],  k in {0.1, ..., 0.9},

with E[e(U)] = 1. The e-CUSUM detector restarts at 1:

    M_t = max(1, M_{t-1}) * e(p_t),

and alarms when M_t >= 1/delta. Because the product started at any
restart time s is a nonnegative test martingale with initial value 1,
Ville's inequality plus a union bound over restart times and the two
sides gives, under exchangeability,

    P( any alarm within m monitored minutes ) <= 2 m delta,

equivalently an average run length to false alarm of at least
1/(2 delta). No window length, no variance estimate, no tuned
threshold; delta is the only parameter and it is a probability.

Per-minute cost in this Python implementation: O(log t) search plus O(t) list insertion, then two multiplications.
"""

import bisect
import numpy as np

KAPPAS = np.arange(0.1, 0.95, 0.1)


def power_e(p, eps=1e-12):
    p = min(max(p, eps), 1 - eps)
    return float(np.mean(KAPPAS * p ** (KAPPAS - 1)))


def warm_stats(xs, warmup, floor=1.0):
    """Warmup mean and standard deviation for the classical charts.

    The standard deviation is floored at one update per minute, the
    natural unit of the count, so that a warmup of constant counts does
    not produce an unbounded standardized score.
    """
    return float(np.mean(xs[:warmup])), max(float(np.std(xs[:warmup])), floor)


def vigil(xs, warmup=60, delta=1e-4, seed=0, discard=0):
    """Two one-sided conformal e-CUSUMs over a count series.

    discard: initial minutes fed to nothing (transient, e.g. path-table
             fill for novelty scores)
    warmup:  minutes used only to build rank history (no betting)
    Returns dict with log10 trajectories and first alarms per side.
    """
    xs = xs[discard:]
    rng = np.random.RandomState(seed)
    hist = []
    up = dn = 1.0
    thr = 1.0 / delta
    out = {"up": [], "dn": [], "alarms": []}
    for t, x in enumerate(xs):
        n_le = bisect.bisect_right(hist, x)
        n_lt = bisect.bisect_left(hist, x)
        gt = len(hist) - n_le
        eq = (n_le - n_lt) + 1
        n = len(hist) + 1
        p = (gt + rng.uniform() * eq) / n
        bisect.insort(hist, x)
        if t >= warmup:
            up = max(1.0, up) * power_e(p)
            dn = max(1.0, dn) * power_e(1.0 - p)
            if up >= thr:
                out["alarms"].append((t + discard, "surge"))
                up = dn = 1.0            # re-arm after alarm
            elif dn >= thr:
                out["alarms"].append((t + discard, "silence"))
                up = dn = 1.0
        out["up"].append(np.log10(max(up, 1e-2)))
        out["dn"].append(np.log10(max(dn, 1e-2)))
    return out


def cusum(xs, warmup=60, k=0.5, h=10.0, discard=0):
    """Classical one-sided CUSUM, standardized by warmup stats, re-armed
    (statistic reset to 0) after each alarm. Returns list of alarms."""
    xs = xs[discard:]
    mu, sd = warm_stats(xs, warmup)
    S, alarms = 0.0, []
    for t, x in enumerate(xs):
        if t >= warmup:
            S = max(0.0, S + (x - mu) / sd - k)
            if S >= h:
                alarms.append(t + discard)
                S = 0.0
    return alarms


def ewma(xs, warmup=60, lam=0.2, L=4.0, discard=0):
    """Two-sided EWMA control chart, re-armed after each alarm."""
    xs = xs[discard:]
    mu, sd = warm_stats(xs, warmup)
    z_ew, alarms = 0.0, []
    sig = np.sqrt(lam / (2 - lam))
    for t, x in enumerate(xs):
        if t >= warmup:
            z_ew = lam * (x - mu) / sd + (1 - lam) * z_ew
            if abs(z_ew) >= L * sig:
                alarms.append(t + discard)
                z_ew = 0.0
    return alarms


def zscore(xs, warmup=60, L=6.0, discard=0):
    """Fixed z threshold; alarm per crossing minute (max 1 per 10 min)."""
    xs = xs[discard:]
    mu, sd = warm_stats(xs, warmup)
    alarms, last = [], -10**9
    for t, x in enumerate(xs):
        if t >= warmup and (x - mu) / sd >= L and t - last >= 10:
            alarms.append(t + discard)
            last = t
    return alarms
