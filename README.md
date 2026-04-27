# OrderDB — Storage & Retrieval Patterns from Scratch

How do databases store, index, and retrieve data under the hood? This project answers that question through a single evolving case study: building a storage engine for a food delivery platform's order data.

Each chapter introduces a new pattern **because the previous one breaks** under a new requirement. You feel the pain before learning the cure.

## The Journey

| Chapter | Pattern | The Pain It Solves |
|---|---|---|
| [Ch00](orderdb/ch00_foundations/) | **Foundations** — pages, disk I/O, memory hierarchy | Understanding the hardware cost model |
| [Ch01](orderdb/ch01_flat_file/) | **Flat File** — append-only, full scan | Simplest possible storage |
| [Ch02](orderdb/ch02_hash_index/) | **Hash Index** — in-memory hash map → file offset | Point lookups take O(N) → O(1) |
| [Ch03](orderdb/ch03_btree/) | **B-Tree** — sorted balanced tree on disk | Hash can't do range queries |
| [Ch04](orderdb/ch04_lsm_tree/) | **LSM Tree** — memtable + SSTables + compaction | B-tree writes are random I/O |
| [Ch05](orderdb/ch05_bloom_filter/) | **Bloom Filter** — probabilistic membership test | LSM reads check too many SSTables |
| [Ch06](orderdb/ch06_wal/) | **Write-Ahead Log** — crash recovery via log replay | Crash loses the memtable |
| [Ch07](orderdb/ch07_mvcc/) | **MVCC** — multi-version concurrency control | Concurrent readers block writers |
| [Ch08](orderdb/ch08_sharding/) | **Sharding** — range and hash partitioning | Single node is full |
| [Ch09](orderdb/ch09_replication/) | **Replication** — leader-follower, quorum | Single node can die |
| [Ch10](orderdb/ch10_query_planning/) | **Query Planning** — cost-based optimization | Users write complex queries |
| [Ch11](orderdb/ch11_synthesis/) | **Synthesis** — full engine + decision framework | When to use what |

## What Each Chapter Includes

- **The Scene** — narrative that makes you feel the problem before learning the solution
- **Working Python code** — actual implementations you can run, not pseudocode
- **Interactive visualization** (`visual.html`) — animate B-tree splits, LSM compaction, bloom filter checks, etc.
- **Production depth** — how PostgreSQL, RocksDB, SQLite, and others implement this
- **Trade-offs table** — comparing to previous approaches
- **Bridge** — showing why this approach hits a wall, motivating the next chapter

## Quick Start

```bash
# Clone and install
git clone https://github.com/s4um1l/storage-retrieval.git
cd storage-retrieval
uv sync --group dev

# Run any chapter
uv run python -m orderdb.ch00_foundations
uv run python -m orderdb.ch03_btree
uv run python -m orderdb.ch11_synthesis

# Run all tests
uv run pytest -v

# Open any visualization
open orderdb/ch03_btree/visual.html
```

## Benchmarks

Run the same 50K-order workload against every engine and see the trade-offs:

```bash
uv run python -m benchmarks.run
```

```
Engine         | Write          | Write/s        | 500 Reads      | μs/read        | Range
Flat File      | 0.070s         | 709,917/s      | 5.348s         | 10695μs        | 0.0223s
Hash Index     | 0.070s         | 711,127/s      | 0.001s         | 1μs            | 0.0383s
B-Tree         | 2.710s         | 18,452/s       | 0.018s         | 35μs           | 0.0001s
LSM Tree       | 0.037s         | 1,346,017/s    | 0.034s         | 68μs           | 0.0001s
PostgreSQL     | 0.081s         | 619,534/s      | 0.080s         | 160μs          | 0.0005s
```

To include PostgreSQL (requires Docker):

```bash
docker compose up -d
uv sync --group postgres
uv run python -m benchmarks.run --postgres
```

### WAL Crash Test

SIGKILL a writer mid-stream, then recover from the WAL:

```bash
uv run python -m benchmarks.crash_test            # our WAL
uv run python -m benchmarks.crash_test --postgres  # compare with PG's WAL
```

## Design Decisions

**Zero external dependencies.** Every data structure is built from scratch using Python's `struct` module for binary formats. The only imports are stdlib: `struct`, `os`, `hashlib`, `bisect`, `zlib`, `threading`, `tempfile`, `time`, `dataclasses`, `enum`, `random`, `pathlib`, `math`.

**Fixed-size records.** The `Order` data model is exactly 33 bytes when serialized. This simplification lets chapters do direct offset arithmetic (`record_n = n × 33`), keeping the focus on storage patterns rather than string encoding.

**Chapters build on each other.** Ch02 wraps Ch01's `FlatFileStore`. Ch06 adds WAL to Ch04's LSM tree. Ch11 composes everything. Import chains are explicit — you can trace how each layer adds to the previous one.

**Single data model throughout.** Every chapter uses the same `Order` from a food delivery platform. You're always working with the same data, watching the storage engine evolve around it.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) for package management
