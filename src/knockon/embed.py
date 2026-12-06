"""Header text as vectors: hashed character trigrams, so header search tolerates typos, spacing and word order.

No model and no network: a stable hash of each trigram picks one of DIM buckets, and the vector is L2-normalised.
Relate stores the vectors on Header nodes and searches them through a vector index (cosine).
"""

from __future__ import annotations

import math
import re
import zlib

DIM = 512
_WORD = re.compile(r"[a-z0-9]+")


def normalise(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


def embed(text: str) -> list[float]:
    t = normalise(text)
    v = [0.0] * DIM
    if not t:
        return v
    for word in t.split():
        padded = f" {word} "
        for i in range(len(padded) - 2):
            v[zlib.crc32(padded[i:i + 3].encode()) % DIM] += 1.0
        v[zlib.crc32(word.encode()) % DIM] += 2.0  # whole words weigh more than their trigrams
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]
