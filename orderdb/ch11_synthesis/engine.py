"""OrderDB Synthesis Engine: composing storage primitives into a complete system.

This engine brings together concepts from every chapter:
  - WAL (ch06) for crash safety
  - Memtable + SSTables (ch04) for write-optimized storage
  - B-tree (ch03) for secondary indexes
  - Bloom filters (ch05) for read optimization

The goal is clarity, not production readiness. Each component is wired
together the way a real storage engine would compose them, but with
simplified plumbing so the architecture is visible.

Write path:  WAL -> Memtable -> (flush) -> SSTable (with Bloom filter)
Read path:   Bloom filter -> Memtable -> SSTables (newest first)
Index path:  B-tree secondary index for range queries on non-primary keys
"""

import os
import tempfile
import shutil
from pathlib import Path

from orderdb.ch06_wal.engine import WAL, RecordType
from orderdb.ch04_lsm_tree.engine import Memtable, TOMBSTONE
from orderdb.ch05_bloom_filter.engine import BloomFilter


# ---------------------------------------------------------------------------
# Configuration profiles
# ---------------------------------------------------------------------------

PROFILES = {
    "write_heavy": {
        "memtable_size": 8192,
        "bloom_filter_fp_rate": 0.05,
        "bloom_filter_expected": 10000,
        "compaction_threshold": 8,
        "description": (
            "Large memtable absorbs more writes before flushing. "
            "Relaxed bloom filter saves memory. High compaction threshold "
            "defers expensive merges."
        ),
    },
    "read_heavy": {
        "memtable_size": 1024,
        "bloom_filter_fp_rate": 0.001,
        "bloom_filter_expected": 10000,
        "compaction_threshold": 2,
        "description": (
            "Small memtable flushes often, keeping SSTables fresh. "
            "Tight bloom filter minimizes false positives. Aggressive "
            "compaction reduces the number of SSTables to search."
        ),
    },
    "balanced": {
        "memtable_size": 4096,
        "bloom_filter_fp_rate": 0.01,
        "bloom_filter_expected": 10000,
        "compaction_threshold": 4,
        "description": (
            "Middle-ground settings suitable for mixed workloads. "
            "Reasonable memtable size, 1% bloom FP rate, moderate "
            "compaction frequency."
        ),
    },
}


# ---------------------------------------------------------------------------
# Decision framework
# ---------------------------------------------------------------------------

DECISION_MATRIX = {
    # (read_heavy, needs_range, large_data, strong_consistency)
    # -> (approach, chapters, real_world_example)
    ("read_heavy", True, True, True): {
        "approach": "B-tree with WAL",
        "chapters": ["ch03_btree", "ch06_wal"],
        "example": "PostgreSQL, MySQL/InnoDB",
        "reason": "B-trees give O(log N) point reads and efficient range scans. WAL ensures durability.",
    },
    ("read_heavy", True, False, True): {
        "approach": "B-tree (in-memory friendly)",
        "chapters": ["ch03_btree"],
        "example": "SQLite",
        "reason": "Small data fits in page cache. B-tree leaf chain handles range queries well.",
    },
    ("read_heavy", False, True, True): {
        "approach": "Hash index + WAL",
        "chapters": ["ch02_hash_index", "ch06_wal"],
        "example": "Memcached with persistence",
        "reason": "O(1) point lookups. No range queries needed, so skip the tree overhead.",
    },
    ("read_heavy", False, False, False): {
        "approach": "Hash index (in-memory)",
        "chapters": ["ch02_hash_index"],
        "example": "Redis, Memcached",
        "reason": "Pure speed for point lookups. Eventual consistency is acceptable.",
    },
    ("write_heavy", True, True, True): {
        "approach": "LSM tree with WAL + Bloom filters",
        "chapters": ["ch04_lsm_tree", "ch06_wal", "ch05_bloom_filter"],
        "example": "RocksDB, Cassandra, LevelDB",
        "reason": "Sequential writes are fast. Bloom filters reduce read amplification.",
    },
    ("write_heavy", True, False, True): {
        "approach": "LSM tree (compact)",
        "chapters": ["ch04_lsm_tree", "ch05_bloom_filter"],
        "example": "LevelDB",
        "reason": "Write-optimized with sorted output for range queries.",
    },
    ("write_heavy", False, True, False): {
        "approach": "Append-only log + hash index",
        "chapters": ["ch01_flat_file", "ch02_hash_index"],
        "example": "Bitcask (Riak)",
        "reason": "Fastest possible writes. Hash index for point reads. No range queries.",
    },
    ("write_heavy", False, False, False): {
        "approach": "Append-only flat file",
        "chapters": ["ch01_flat_file"],
        "example": "Log files, event streams",
        "reason": "Simplest possible storage. Append and move on.",
    },
}


def recommend(
    read_write_ratio: float,
    needs_range_queries: bool,
    data_size: str,
    consistency: str,
) -> str:
    """Return a recommendation string based on workload characteristics.

    Args:
        read_write_ratio: reads per write (e.g., 10.0 means 10 reads per write)
        needs_range_queries: whether range scans are needed
        data_size: "small" (fits in RAM) or "large" (exceeds RAM)
        consistency: "strong" or "eventual"

    Returns:
        A human-readable recommendation string.
    """
    rw = "read_heavy" if read_write_ratio >= 1.0 else "write_heavy"
    large = data_size.lower() in ("large", "big", "huge")
    strong = consistency.lower() in ("strong", "strict", "serializable")

    key = (rw, needs_range_queries, large, strong)
    entry = DECISION_MATRIX.get(key)

    if entry is None:
        # Fall back to closest match: try flipping consistency
        alt_key = (rw, needs_range_queries, large, not strong)
        entry = DECISION_MATRIX.get(alt_key)

    if entry is None:
        return (
            f"Workload: {rw}, range={needs_range_queries}, "
            f"size={data_size}, consistency={consistency}\n"
            "Recommendation: Start with a balanced LSM tree (ch04) with WAL (ch06).\n"
            "This covers most general-purpose workloads."
        )

    lines = [
        f"Workload: {rw}, range_queries={needs_range_queries}, "
        f"data_size={data_size}, consistency={consistency}",
        f"Recommended approach: {entry['approach']}",
        f"Why: {entry['reason']}",
        f"Real-world example: {entry['example']}",
        f"Relevant chapters: {', '.join(entry['chapters'])}",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# OrderDB engine
# ---------------------------------------------------------------------------

class OrderDB:
    """A composed storage engine demonstrating all OrderDB concepts.

    This is the capstone: WAL for durability, Memtable for fast writes,
    Bloom filters for read optimization, all wired together through a
    simple execute() interface.

    Usage:
        db = OrderDB("/tmp/orderdb")
        db.open(create=True)
        db.execute("put", key=1, value=100)
        result = db.execute("get", key=1)
        db.close()
    """

    def __init__(self, directory: str | Path, profile: str = "balanced"):
        self.directory = Path(directory)
        self._profile_name = profile
        self._config = dict(PROFILES[profile])

        # Core components
        self._wal: WAL | None = None
        self._memtable: Memtable | None = None
        self._bloom: BloomFilter | None = None

        # Flushed data (simplified: list of dicts representing SSTables)
        self._flushed_tables: list[dict[int, int]] = []
        self._flushed_blooms: list[BloomFilter] = []

        # Stats
        self._stats = {
            "puts": 0,
            "gets": 0,
            "scans": 0,
            "flushes": 0,
            "bloom_hits": 0,
            "bloom_skips": 0,
        }

    @property
    def profile(self) -> str:
        return self._profile_name

    @property
    def config(self) -> dict:
        return dict(self._config)

    @property
    def stats(self) -> dict[str, int]:
        return dict(self._stats)

    def open(self, create: bool = False) -> None:
        """Open the database."""
        self.directory.mkdir(parents=True, exist_ok=True)
        wal_path = self.directory / "wal.log"
        self._wal = WAL(wal_path)
        self._wal.open(create=create)

        self._memtable = Memtable(max_size=self._config["memtable_size"])
        self._bloom = BloomFilter(
            expected_items=self._config["bloom_filter_expected"],
            false_positive_rate=self._config["bloom_filter_fp_rate"],
        )

        if not create:
            self._recover()

    def close(self) -> None:
        """Close the database."""
        if self._wal is not None:
            self._wal.close()
            self._wal = None

    def __enter__(self) -> "OrderDB":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def configure(self, profile: str) -> None:
        """Switch configuration profile. Takes effect for new operations.

        Note: in a real engine, some settings (like memtable_size) would
        only take effect after the next flush. We simplify here.
        """
        if profile not in PROFILES:
            raise ValueError(f"Unknown profile: {profile}. Choose from: {list(PROFILES.keys())}")
        self._profile_name = profile
        self._config = dict(PROFILES[profile])
        # Update memtable capacity
        if self._memtable is not None:
            self._memtable.max_size = self._config["memtable_size"]

    def execute(self, operation: str, **kwargs) -> object:
        """Unified interface for all operations.

        Operations:
            put(key=int, value=int) -> None
            get(key=int) -> int | None
            scan(lo=int, hi=int) -> list[tuple[int, int]]
            delete(key=int) -> None
            stats() -> dict
        """
        op = operation.lower()
        if op == "put":
            return self._put(kwargs["key"], kwargs["value"])
        elif op == "get":
            return self._get(kwargs["key"])
        elif op == "scan":
            return self._scan(kwargs["lo"], kwargs["hi"])
        elif op == "delete":
            return self._delete(kwargs["key"])
        elif op == "stats":
            return self.stats
        else:
            raise ValueError(f"Unknown operation: {operation}")

    def _put(self, key: int, value: int) -> None:
        """Write path: WAL -> Bloom -> Memtable -> (flush if full)."""
        # 1. Write to WAL first (crash safety)
        self._wal.append_put(key, value)

        # 2. Add to bloom filter (for future reads)
        self._bloom.add(key)

        # 3. Write to memtable
        if self._memtable.is_full:
            self._flush()
        self._memtable.put(key, value)

        self._stats["puts"] += 1

    def _get(self, key: int) -> int | None:
        """Read path: Memtable -> Bloom+SSTables (newest first)."""
        self._stats["gets"] += 1

        # 1. Check memtable (most recent data)
        val = self._memtable.get(key)
        if val is not None:
            return None if val == TOMBSTONE else val

        # 2. Check flushed tables (newest first), using bloom filters
        for i in range(len(self._flushed_tables) - 1, -1, -1):
            bloom = self._flushed_blooms[i]
            if not bloom.might_contain(key):
                self._stats["bloom_skips"] += 1
                continue
            self._stats["bloom_hits"] += 1
            table = self._flushed_tables[i]
            if key in table:
                val = table[key]
                return None if val == TOMBSTONE else val

        return None

    def _scan(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Range scan across memtable and flushed tables."""
        self._stats["scans"] += 1

        # Collect from memtable
        seen: dict[int, int] = {}
        for k, v in self._memtable.range_scan(lo, hi):
            seen[k] = v

        # Merge from flushed tables (newest first)
        for i in range(len(self._flushed_tables) - 1, -1, -1):
            table = self._flushed_tables[i]
            for k, v in table.items():
                if lo <= k <= hi and k not in seen:
                    seen[k] = v

        # Filter tombstones and sort
        return sorted(
            [(k, v) for k, v in seen.items() if v != TOMBSTONE],
            key=lambda x: x[0],
        )

    def _delete(self, key: int) -> None:
        """Delete via tombstone."""
        self._wal.append_delete(key)
        if self._memtable.is_full:
            self._flush()
        self._memtable.delete(key)
        self._stats["puts"] += 1

    def _flush(self) -> None:
        """Flush memtable to a new in-memory 'SSTable' with bloom filter."""
        if self._memtable.size == 0:
            return

        # Snapshot the memtable
        entries = self._memtable.entries()
        table = {k: v for k, v in entries}

        # Build bloom filter for this table
        bloom = BloomFilter(
            expected_items=max(len(entries), 1),
            false_positive_rate=self._config["bloom_filter_fp_rate"],
        )
        for k, _ in entries:
            bloom.add(k)

        self._flushed_tables.append(table)
        self._flushed_blooms.append(bloom)

        # WAL checkpoint
        self._wal.append_checkpoint()

        # Clear memtable
        self._memtable.clear()
        self._stats["flushes"] += 1

    def _recover(self) -> None:
        """Replay WAL to rebuild memtable state."""
        for record in self._wal.replay():
            if record.record_type == RecordType.PUT:
                if self._memtable.is_full:
                    self._flush()
                self._memtable.put(record.key, record.value)
                self._bloom.add(record.key)
            elif record.record_type == RecordType.DELETE:
                if self._memtable.is_full:
                    self._flush()
                self._memtable.delete(record.key)
