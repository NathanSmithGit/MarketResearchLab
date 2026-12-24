"""FinBERT, the second tone measure: a language model that judges whole sentences."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

SOURCE = "https://huggingface.co/Xenova/finbert (ONNX copy of ProsusAI/finbert)"
POSITIVE, NEGATIVE = 0, 1


class FinBert:
    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        from mrl.search.embed import _providers

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(256)
        self.tokenizer.enable_padding()
        self.session = ort.InferenceSession(str(folder / "model.onnx"), providers=_providers())
        self.inputs = [i.name for i in self.session.get_inputs()]

    def sentences(self, texts: list[str]) -> np.ndarray:
        """Positive minus negative probability of each sentence."""
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out = np.zeros(len(texts))
        for start in range(0, len(order), 16):
            batch = order[start:start + 16]
            enc = self.tokenizer.encode_batch([texts[i] for i in batch])
            feed = {"input_ids": [e.ids for e in enc], "attention_mask": [e.attention_mask for e in enc],
                    "token_type_ids": [e.type_ids for e in enc]}
            logits = self.session.run(None, {k: np.array(feed[k], dtype=np.int64) for k in self.inputs})[0]
            p = np.exp(logits - logits.max(axis=1, keepdims=True))
            p /= p.sum(axis=1, keepdims=True)
            out[batch] = p[:, POSITIVE] - p[:, NEGATIVE]
        return out

    def tone(self, prose: str) -> float:
        parts = [s for line in prose.splitlines() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line)]
        parts = [s for s in parts if len(s.split()) >= 4]
        return float(self.sentences(parts).mean()) if parts else float("nan")
