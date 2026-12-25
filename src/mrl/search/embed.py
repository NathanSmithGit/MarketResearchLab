"""Embeddings: vectors that place text with similar meaning close together.

Runs on the GPU through DirectML when `onnxruntime-directml` is installed, and on
the CPU otherwise. Vectors are cached per filing and keyed by the text itself, so
re-indexing only embeds chunks that changed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from functools import cached_property
from pathlib import Path

import numpy as np

DENSE_MODEL = "BAAI/bge-small-en-v1.5"
DENSE_DIM = 384
# bge models are trained with this instruction in front of queries (not passages).
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def _providers() -> list[str]:
    import onnxruntime as ort

    available = ort.get_available_providers()
    gpu = [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider") if p in available]
    return gpu[:1] + ["CPUExecutionProvider"]


class Embedder:
    def __init__(self, cache_dir: Path | None = None):
        self.cache_dir = cache_dir

    @cached_property
    def _dense(self):
        from fastembed import TextEmbedding

        return TextEmbedding(DENSE_MODEL, providers=_providers())

    def dense(self, texts: Sequence[str]) -> np.ndarray:
        # Similar lengths together: less padding, much faster batches.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out = np.zeros((len(texts), DENSE_DIM), dtype=np.float32)
        for i, vec in zip(order, self._dense.embed([texts[i] for i in order], batch_size=32)):
            out[i] = vec
        return out

    def dense_cached(self, texts: Sequence[str], key: str) -> np.ndarray:
        """Embed one filing's texts, reusing vectors for unchanged texts."""
        if self.cache_dir is None:
            return self.dense(texts)
        path = self.cache_dir / DENSE_MODEL.split("/")[-1] / f"{key}.npz"
        hashes = np.array([hashlib.sha1(t.encode()).hexdigest() for t in texts])
        known: dict[str, np.ndarray] = {}
        if path.exists():
            with np.load(path) as saved:
                known = dict(zip(saved["hashes"].tolist(), saved["vectors"]))
        missing = [i for i, h in enumerate(hashes) if h not in known]
        if missing:
            for i, vec in zip(missing, self.dense([texts[i] for i in missing])):
                known[str(hashes[i])] = vec
        vectors = np.stack([known[str(h)] for h in hashes])
        if missing:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                np.savez(path, hashes=hashes, vectors=vectors)
            except PermissionError:  # a folder mounted into Docker may be read-only
                print(f"note: can't save vectors in {self.cache_dir}; they'll be recomputed next time")
        return vectors

    def query(self, text: str) -> list[float]:
        return next(iter(self._dense.embed([QUERY_PREFIX + text]))).tolist()
