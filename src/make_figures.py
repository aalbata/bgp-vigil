"""Figures for the letter from results/results.json.

    fig_incidents.pdf   origin-scoped activity and surge statistic for every
                        incident session, with alarms and the public onset
    fig_tradeoff.pdf    ordinary-day alarms against mean detection delay:
                        operating curves of every baseline, their calibrated
                        out-of-sample operating points, and VIGIL

Usage: python src/make_figures.py results/results.json figures
"""

import json
import sys

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams.update({
    "font.size": 7, "font.family": "serif",
    "axes.linewidth": 0.5, "lines.linewidth": 0.9,
    "legend.fontsize": 6, "legend.framealpha": 0.9,
    "xtick.labelsize": 6, "ytick.labelsize": 6,
    "figure.dpi": 300,
})

R = json.load(open(sys.argv[1]))
out = sys.argv[2]
BLUE, RED, GREY = "#4878a8", "#c44e52", "#666666"
LOG_THR = -np.log10(R["delta"])


def hhmm_axis(ax, t0, n, step=60):
    ticks = list(range(0, n, step))
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{(t0 + 60 * i) % 86400 // 3600:02d}:{(t0 + 60 * i) % 3600 // 60:02d}"
                        for i in ticks])


# ---- Fig 1: every incident session ----
keys = list(R["traces"])
ncol = 2
nrow = int(np.ceil(len(keys) / ncol))
fig, axes = plt.subplots(nrow, ncol, figsize=(3.45, 0.95 * nrow + 0.25))
axes = np.atleast_2d(axes).ravel()
for ax, key in zip(axes, keys):
    tr = R["traces"][key]
    xs = np.array(tr["counts"]); up = np.array(tr["up"])
    ax.semilogy(np.arange(len(xs)), xs + 1, color=BLUE, lw=0.7)
    ax.axvline(tr["onset_idx"], color="k", ls=":", lw=0.7)
    ax.set_ylim(1, max(10 ** 4.5, (xs.max() + 1) * 1.5))
    ax.tick_params(axis="y", colors=BLUE, length=2, pad=1)
    ax2 = ax.twinx()
    ax2.plot(np.arange(len(up)), up, color=RED, lw=0.8)
    ax2.axhline(LOG_THR, color="k", ls="--", lw=0.6)
    for a in tr["alarms"]:
        ax2.plot(a, LOG_THR + 0.3, marker="v", color=RED, ms=3, clip_on=False)
    ax2.set_ylim(-2.2, LOG_THR + 1.6)
    ax2.tick_params(axis="y", colors=RED, length=2, pad=1)
    hhmm_axis(ax, tr["t0"], len(xs), step=120)
    ax.tick_params(axis="x", length=2, pad=1)
    ax.text(0.02, 0.93, f"{tr['label']}, AS{tr['origin']}", transform=ax.transAxes,
            fontsize=6, va="top")
for ax in axes[len(keys):]:
    ax.axis("off")
fig.text(0.005, 0.5, "updates/min + 1 (blue)", rotation=90, va="center", fontsize=6, color=BLUE)
fig.text(0.995, 0.5, r"$\log_{10} M_t$ (red)", rotation=270, va="center", fontsize=6, color=RED)
fig.tight_layout(pad=0.25, h_pad=0.4, w_pad=1.2, rect=(0.02, 0, 0.98, 1))
fig.savefig(f"{out}/fig_incidents.pdf")
plt.close(fig)

# ---- Fig 2: ordinary-day alarms vs detection delay ----
fig, ax = plt.subplots(figsize=(3.45, 2.1))
style = {"cusum": ("o", "#4878a8", "CUSUM"), "ewma": ("s", "#55a868", "EWMA"),
         "zscore": ("^", "#8172b2", "z-score"), "iforest": ("D", "#dd8452", "Isolation Forest"),
         "autoencoder": ("P", "#937860", "Autoencoder")}
n_inc = len(R["traces"])
for meth, (m, c, lab) in style.items():
    pts = R["curves"].get(meth)
    if not pts:
        continue
    full = [(p["ordinary_alarms"], p["mean_delay"]) for p in pts if p["detected"] == n_inc]
    part = [(p["ordinary_alarms"], p["mean_delay"]) for p in pts
            if p["detected"] < n_inc and p["mean_delay"] is not None]
    if full:
        xs, ys = zip(*sorted(full))
        ax.plot(xs, ys, marker=m, ms=2.5, color=c, lw=0.7, label=lab, zorder=2)
    if part:
        xs, ys = zip(*part)
        ax.scatter(xs, ys, marker=m, s=10, facecolors="none", edgecolors=c, lw=0.6, zorder=2)
    cal = R["calibrated"].get(meth)
    if cal and cal["mean_delay"] is not None:
        ax.scatter([max(cal["ordinary_alarms"], 0.7)], [cal["mean_delay"]], marker=m, s=34,
                   color=c, edgecolors="k", lw=0.7, zorder=4)
v = R["curves"]["vigil"]
sweep = [(float(k), s["ordinary_alarms_mean"], s["mean_delay"]) for k, s in R.get("delta_sweep", {}).items()
         if s["mean_delay"] is not None]
sweep.append((R["delta"], v["ordinary_alarms_mean"], v["mean_delay"]))
sweep.sort(key=lambda t: t[1])
ax.plot([t[1] for t in sweep], [t[2] for t in sweep], color=RED, lw=0.8, ls="--", zorder=4)
for dlt, x, y in sweep:
    if dlt != R["delta"]:
        ax.scatter([x], [y], marker="*", s=45, color=RED, edgecolors="k", lw=0.4, zorder=5)
        off = (-30, 6) if dlt < R["delta"] else (6, -9)
        ax.annotate(rf"$\delta=10^{{{int(round(np.log10(dlt)))}}}$", (x, y), xytext=off,
                    textcoords="offset points", fontsize=5.5, color=RED)
ax.scatter([v["ordinary_alarms_mean"]], [v["mean_delay"]], marker="*", s=120, color=RED,
           edgecolors="k", lw=0.5, label=r"VIGIL ($\delta=10^{-4}$)", zorder=6)
ax.set_xscale("log")
shown = [p["mean_delay"] for m in style for p in R["curves"].get(m, []) if p["mean_delay"] is not None]
ax.set_ylim(-0.5, min(max(shown + [10]) + 3, 40))
ax.set_xlabel(f"alarms on {R['ordinary']['route-views2']['streams']} ordinary-day streams (log scale)")
ax.set_ylabel(f"mean detection delay,\n{n_inc} incidents (min)")
ax.set_ylim(bottom=-0.3)
ax.legend(loc="upper right", ncol=2, handlelength=1.2)
fig.tight_layout(pad=0.3)
fig.savefig(f"{out}/fig_tradeoff.pdf")
plt.close(fig)
print("figures written")
