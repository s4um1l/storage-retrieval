# Chapter 06: Write-Ahead Log (WAL) — Crash Recovery

## The Scene

3am. The QuickBite server process crashes. When it restarts, the memtable is gone — it was in RAM. The last 4,096 orders (one full memtable that hadn't been flushed to an SSTable yet) are lost. Customers call: "I placed an order but it disappeared!"

The fix: before updating the memtable, write to a sequential log on disk. If we crash, replay the log to reconstruct everything. This is the Write-Ahead Log — the foundation of every durable database.

## How It Works

```
Write path (with WAL):
  put(key, value) → WAL (append to log on disk)
                   → Memtable (update in RAM)
                   → (eventually) SSTable (flush to disk)

Crash recovery:
  1. Find the WAL file
  2. Read records forward, checking CRC on each
  3. Replay PUT and DELETE operations into a fresh memtable
  4. Stop at first corrupted CRC (= incomplete write at crash time)
```

### Record Format

```
┌──────────┬──────────┬──────────┬─────────────────┐
│ length   │ CRC32    │ type     │ data             │
│ 4 bytes  │ 4 bytes  │ 1 byte   │ variable         │
└──────────┴──────────┴──────────┴─────────────────┘
                                   PUT:    key(8B) + value(8B)
                                   DELETE: key(8B)
                                   CHECKPOINT: (empty)
```

The CRC32 is computed over `type + data`. If the process crashed mid-write, the CRC won't match, and we stop replay there — we never read garbage data.

## Systems Constraints

| Metric | Value |
|---|---|
| Write overhead | 25 bytes per PUT (9B header + 16B payload) |
| Sync cost | ~100μs per fsync (SSD), dominates write latency |
| Recovery time | Linear in WAL size: ~50K records/sec |
| Space overhead | WAL size = sum of all unflushed writes |

### The Durability Spectrum

| Mode | Behavior | Risk |
|---|---|---|
| No sync | WAL write goes to OS buffer | Lose data if OS/hardware crashes |
| Batch sync | fsync every N writes | Lose up to N writes on crash |
| Sync each | fsync every write | No data loss; 100x slower |

## Production Depth

- **PostgreSQL**: WAL with configurable sync modes (`synchronous_commit`). Supports full-page writes to handle torn pages. WAL is also used for replication.
- **SQLite**: WAL mode (`PRAGMA journal_mode=WAL`) allows concurrent readers during writes. The WAL is checkpointed back to the main database file.
- **InnoDB (MySQL)**: Redo log (functionally equivalent to WAL). Group commit batches multiple transactions' fsync into one.
- **RocksDB**: WAL per column family. Can disable WAL for performance at the cost of durability.

## Trade-offs

| Metric | Without WAL | With WAL |
|---|---|---|
| Write durability | Lose unflushed memtable | Durable (after sync) |
| Write performance | O(1) memory only | O(1) + sequential disk write |
| Recovery | Lost data | Replay log |
| Complexity | Simple | Moderate (CRC, replay logic) |
| Disk usage | 0 extra | WAL file (~25 bytes/write) |

## Bridge to Chapter 07

Our storage engine is now crash-safe for a single writer. But what about concurrent access? If a reader is scanning orders while a writer is inserting a new one, the reader might see inconsistent data — a half-updated index, or a new order appearing mid-scan.

MVCC (Multi-Version Concurrency Control) solves this by keeping multiple versions of each key. Each reader sees a consistent snapshot as of its start time, without blocking writers.

```bash
python -m orderdb.ch07_mvcc
```
