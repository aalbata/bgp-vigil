"""Learning-based baseline detectors on the same per-minute stream.

Two unsupervised anomaly scorers are trained on ordinary-day streams and
applied online to a test stream:

    iforest      Isolation Forest on a causal feature vector
    autoencoder  a small multilayer perceptron trained to reconstruct the
                 same feature vector; the score is the reconstruction error

Features at minute t use only x_1, ..., x_t. Both scorers alarm when the
score reaches a threshold chosen on calibration streams, with a ten-minute
suppression after each alarm so that alarms count events rather than
minutes, matching the z-score rule in monitor.py.
"""

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.neural_network import MLPRegressor

WARMUP = 60
SUPPRESS = 10


def features(xs, warmup=WARMUP):
    """Causal feature matrix for minutes warmup..T-1 of a count series."""
    y = np.log1p(np.asarray(xs, dtype=float))
    rows = []
    for t in range(warmup, len(y)):
        w15 = y[t - 15:t]
        w5 = y[t - 5:t + 1]
        rows.append([
            y[t],
            y[t] - w15.mean(),
            y[t] - w15.max(),
            w15.std(),
            w5.mean(),
            y[t - 1],
            y[t - 2],
            y[t] - y[t - 60:t].mean(),
        ])
    return np.array(rows)


class Scorer:
    """Fit on a list of training streams; score a stream causally."""

    def __init__(self, kind, seed=0):
        self.kind = kind
        self.seed = seed
        self.mu = self.sd = None
        self.model = None

    def fit(self, streams):
        X = np.vstack([features(s) for s in streams])
        self.mu = X.mean(axis=0)
        self.sd = X.std(axis=0) + 1e-9
        Z = (X - self.mu) / self.sd
        if self.kind == "iforest":
            self.model = IsolationForest(n_estimators=200, random_state=self.seed)
            self.model.fit(Z)
        elif self.kind == "autoencoder":
            self.model = MLPRegressor(hidden_layer_sizes=(8, 3, 8), activation="tanh",
                                      max_iter=2000, random_state=self.seed)
            self.model.fit(Z, Z)
        else:
            raise ValueError(self.kind)
        return self

    def scores(self, xs):
        """Anomaly score per minute from WARMUP onward (higher = more anomalous)."""
        Z = (features(xs) - self.mu) / self.sd
        if self.kind == "iforest":
            return -self.model.score_samples(Z)
        rec = self.model.predict(Z)
        return ((rec - Z) ** 2).mean(axis=1)


def alarms_from_scores(scores, thr, warmup=WARMUP, suppress=SUPPRESS):
    """Alarm minutes (stream index) for a score series starting at warmup."""
    alarms, last = [], -10 ** 9
    for i, s in enumerate(scores):
        t = i + warmup
        if s >= thr and t - last >= suppress:
            alarms.append(t)
            last = t
    return alarms
