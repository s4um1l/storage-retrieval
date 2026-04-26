"""Sharded key-value store with pluggable partitioning strategies.

Keys are integers (order IDs). A Partitioner decides which shard owns a key.
Each Shard wraps a simple dict (simulating a separate node).

Two strategies:
  - RangePartitioner: split_points divide the key space into contiguous ranges.
  - HashPartitioner:  hash(key) % num_shards for uniform distribution.

The ShardedStore routes put/get/delete/scan to the correct shard, tracks
per-shard operation counts (for hot spot detection), and supports resharding
to a new partitioner (expensive full data migration).
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


# ── Partitioners ──


class Partitioner(ABC):
    """Decides which shard a key belongs to."""

    @abstractmethod
    def shard_for(self, key: int) -> int:
        """Return the shard index [0, num_shards) for the given key."""

    @property
    @abstractmethod
    def num_shards(self) -> int:
        """Total number of shards this partitioner maps to."""


class RangePartitioner(Partitioner):
    """Assigns keys to shards by range boundaries.

    Given split_points [100, 200, 300] the ranges are:
        shard 0: key < 100
        shard 1: 100 <= key < 200
        shard 2: 200 <= key < 300
        shard 3: key >= 300

    num_shards = len(split_points) + 1
    """

    def __init__(self, split_points: list[int]) -> None:
        self._split_points = sorted(split_points)
        self._num_shards = len(self._split_points) + 1

    def shard_for(self, key: int) -> int:
        for i, sp in enumerate(self._split_points):
            if key < sp:
                return i
        return self._num_shards - 1

    @property
    def num_shards(self) -> int:
        return self._num_shards

    @property
    def split_points(self) -> list[int]:
        return list(self._split_points)


class HashPartitioner(Partitioner):
    """Assigns keys by hash(key) % num_shards for uniform distribution.

    Uses a stable hash (MD5 of the string representation) so results
    are deterministic across Python runs (unlike built-in hash()).
    """

    def __init__(self, num_shards: int) -> None:
        if num_shards < 1:
            raise ValueError("num_shards must be >= 1")
        self._num_shards = num_shards

    def shard_for(self, key: int) -> int:
        digest = hashlib.md5(str(key).encode()).hexdigest()
        return int(digest, 16) % self._num_shards

    @property
    def num_shards(self) -> int:
        return self._num_shards


# ── Shard ──


class Shard:
    """A single shard wrapping an in-memory dict (simulates a separate node)."""

    def __init__(self, shard_id: int) -> None:
        self.shard_id = shard_id
        self._data: dict[int, Any] = {}

    def put(self, key: int, value: Any) -> None:
        self._data[key] = value

    def get(self, key: int) -> Any | None:
        return self._data.get(key)

    def delete(self, key: int) -> bool:
        """Delete key. Returns True if it existed."""
        if key in self._data:
            del self._data[key]
            return True
        return False

    def scan(self, lo: int, hi: int) -> list[tuple[int, Any]]:
        """Return sorted (key, value) pairs where lo <= key < hi."""
        return sorted(
            (k, v) for k, v in self._data.items() if lo <= k < hi
        )

    def all_items(self) -> list[tuple[int, Any]]:
        """Return all (key, value) pairs (for resharding)."""
        return list(self._data.items())

    def __len__(self) -> int:
        return len(self._data)

    def __repr__(self) -> str:
        return f"Shard({self.shard_id}, keys={len(self._data)})"


# ── ShardedStore ──


class ShardedStore:
    """Routes operations to the correct shard via the partitioner.

    Tracks per-shard operation counts for hot spot detection.
    """

    def __init__(self, partitioner: Partitioner) -> None:
        self._partitioner = partitioner
        n = partitioner.num_shards
        self._shards: list[Shard] = [Shard(i) for i in range(n)]
        # ops_count[shard_id] = number of operations routed there
        self._ops_count: list[int] = [0] * n

    # ── Core operations ──

    def put(self, key: int, value: Any) -> int:
        """Store key-value. Returns the shard id it was routed to."""
        sid = self._partitioner.shard_for(key)
        self._shards[sid].put(key, value)
        self._ops_count[sid] += 1
        return sid

    def get(self, key: int) -> Any | None:
        """Retrieve value by key."""
        sid = self._partitioner.shard_for(key)
        self._ops_count[sid] += 1
        return self._shards[sid].get(key)

    def delete(self, key: int) -> bool:
        """Delete key. Returns True if it existed."""
        sid = self._partitioner.shard_for(key)
        self._ops_count[sid] += 1
        return self._shards[sid].delete(key)

    def scan(self, lo: int, hi: int) -> list[tuple[int, Any]]:
        """Range scan across all shards, returning sorted results.

        For range partitioning this could be optimized to skip irrelevant
        shards, but we scan all shards for correctness with any partitioner.
        """
        results: list[tuple[int, Any]] = []
        for shard in self._shards:
            results.extend(shard.scan(lo, hi))
        results.sort(key=lambda kv: kv[0])
        return results

    # ── Hot spot detection ──

    @property
    def ops_count(self) -> list[int]:
        """Per-shard operation counts."""
        return list(self._ops_count)

    def hottest_shard(self) -> tuple[int, int]:
        """Return (shard_id, count) of the busiest shard."""
        max_ops = max(self._ops_count)
        sid = self._ops_count.index(max_ops)
        return sid, max_ops

    def load_imbalance(self) -> float:
        """Ratio of max to mean ops. 1.0 = perfectly balanced.

        Returns 0.0 if no operations have been performed.
        """
        total = sum(self._ops_count)
        if total == 0:
            return 0.0
        mean = total / len(self._ops_count)
        return max(self._ops_count) / mean

    def reset_stats(self) -> None:
        """Reset operation counters."""
        self._ops_count = [0] * len(self._shards)

    # ── Resharding ──

    def reshard(self, new_partitioner: Partitioner) -> int:
        """Redistribute all data to a new partitioner.

        This is expensive: reads every key-value pair and re-inserts.
        Returns the number of key-value pairs moved.
        """
        # Collect all data
        all_data: list[tuple[int, Any]] = []
        for shard in self._shards:
            all_data.extend(shard.all_items())

        # Rebuild with new partitioner
        self._partitioner = new_partitioner
        n = new_partitioner.num_shards
        self._shards = [Shard(i) for i in range(n)]
        self._ops_count = [0] * n

        # Re-insert everything
        for key, value in all_data:
            sid = self._partitioner.shard_for(key)
            self._shards[sid].put(key, value)

        return len(all_data)

    # ── Introspection ──

    @property
    def partitioner(self) -> Partitioner:
        return self._partitioner

    @property
    def shards(self) -> list[Shard]:
        return list(self._shards)

    def shard_sizes(self) -> list[int]:
        """Number of keys per shard."""
        return [len(s) for s in self._shards]

    def total_keys(self) -> int:
        return sum(len(s) for s in self._shards)

    def __repr__(self) -> str:
        return (
            f"ShardedStore(shards={len(self._shards)}, "
            f"total_keys={self.total_keys()}, "
            f"sizes={self.shard_sizes()})"
        )
