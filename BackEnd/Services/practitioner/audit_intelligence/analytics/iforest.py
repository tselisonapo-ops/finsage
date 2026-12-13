"""FinSage AI Audit Intelligence — Isolation Forest anomaly detection (§8.4).

A compact, dependency-light implementation of the isolation method (Liu, Ting
& Zhou 2008) used by the STAT-02 analytical test. Designed for audit-workpaper
reproducibility:

    * deterministic via an explicit seed — two runs on the same population
      produce identical scores
    * numpy-only (no scikit-learn dependency); degrades cleanly when numpy is
      unavailable (has_numpy() flag checked by the calling test)
    * subsampled trees with the standard path-length anomaly score
      s(x) = 2 ** (-E[h(x)] / c(n)), where c(n) is the average unsuccessful
      BST search path length approximation ln(n) + EulerGamma - ln(n-1)+...

The scores are INDICATORS for auditor review (plan §8.4: statistical methods
"where appropriate"), never conclusions.
"""
from __future__ import annotations

import math
import random
from typing import Optional

try:
    import numpy as _np  # type: ignore
    HAS_NUMPY = True
except Exception:  # pragma: no cover — pure unit-test env may lack numpy
    _np = None  # type: ignore
    HAS_NUMPY = False

_EULER_GAMMA = 0.5772156649015329


def c_factor(n: int) -> float:
    """Average path length of unsuccessful search in a BST over n samples."""
    if n <= 1:
        return 1.0
    if n == 2:
        return 1.0
    return 2.0 * (math.log(n - 1) + _EULER_GAMMA) - (2.0 * (n - 1)) / n


class _Node:
    __slots__ = ("feature", "threshold", "left", "right", "size", "is_leaf")

    def __init__(self, size: int):
        self.size = size
        self.is_leaf = True
        self.feature = None
        self.threshold = None
        self.left = None
        self.right = None


def _build_tree(data: "np.ndarray", depth: int, depth_limit: int,
                rng: random.Random) -> "_Node":
    node = _Node(size=len(data))
    if depth >= depth_limit or len(data) <= 1:
        return node
    lo = data.min(axis=0)
    hi = data.max(axis=0)
    span = hi - lo
    candidates = [i for i in range(len(span)) if span[i] > 0]
    if not candidates:
        return node
    feature = rng.choice(candidates)
    threshold = float(rng.uniform(float(lo[feature]), float(hi[feature])))
    mask = data[:, feature] < threshold
    left, right = data[mask], data[~mask]
    if len(left) == 0 or len(right) == 0:
        return node
    node.is_leaf = False
    node.feature = int(feature)
    node.threshold = threshold
    node.left = _build_tree(left, depth + 1, depth_limit, rng)
    node.right = _build_tree(right, depth + 1, depth_limit, rng)
    return node


def _path_length(node: Optional["_Node"], x: "np.ndarray", depth: int = 0) -> float:
    if node is None:
        return float(depth)
    if node.is_leaf:
        return float(depth + c_factor(node.size))
    branch = node.left if float(x[node.feature]) < node.threshold else node.right
    return _path_length(branch, x, depth + 1)


class IsolationForest:
    """Deterministic subsampled isolation forest for 1-D/2-D audit populations."""

    def __init__(self, n_trees: int = 100, sample_size: int = 256, seed: int = 42):
        self.n_trees = max(1, int(n_trees))
        self.sample_size = max(2, int(sample_size))
        self.seed = int(seed)
        self._trees: list[_Node] = []
        self._n = 0

    def fit(self, values) -> "IsolationForest":
        if not HAS_NUMPY:
            raise RuntimeError("IsolationForest requires numpy")
        data = _np.asarray([[float(v)] for v in values], dtype=float)
        self._n = len(data)
        if self._n == 0:
            return self
        subsample = min(self.sample_size, self._n)
        depth_limit = int(math.ceil(math.log2(max(subsample, 2))))
        self._trees = []
        for t in range(self.n_trees):
            rng = random.Random(self.seed + t)  # per-tree seed → reproducible
            idx = rng.sample(range(self._n), subsample)
            self._trees.append(_build_tree(data[idx], 0, depth_limit, rng))
        return self

    def scores(self, values) -> "np.ndarray":
        """Anomaly score per value: ~0 = normal, approaching 1 = isolated."""
        if not HAS_NUMPY:
            raise RuntimeError("IsolationForest requires numpy")
        data = _np.asarray([[float(v)] for v in values], dtype=float)
        denom = c_factor(min(self.sample_size, self._n)) if self._n else 1.0
        out = _np.zeros(len(data))
        for i, x in enumerate(data):
            mean_h = sum(_path_length(t, x) for t in self._trees) / max(len(self._trees), 1)
            out[i] = 2.0 ** (-mean_h / denom)
        return out

    def fit_scores(self, values) -> "np.ndarray":
        return self.fit(values).scores(values)
