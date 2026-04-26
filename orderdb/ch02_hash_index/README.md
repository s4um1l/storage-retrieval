# Chapter 02: Hash Indexing — O(1) Point Lookups

## The Scene

Your CTO calls at 3am: "The order status page takes 47 seconds. Fix it now."

You stare at the flat file. Finding one order means reading every record. The file is 31MB and growing. The problem isn't writing — appends are fast. The problem is finding.

Insight: what if you kept a map in memory? `order_id → byte offset in file`. One hash computation, one disk seek, one read. O(1) instead of O(N).

You implement it in an hour. The 47-second lookup drops to 0.0001 seconds. Crisis averted. But three new problems are already forming...

## Systems Constraints

| Metric | Value | Notes |
|---|---|---|
| Write | O(1) append + O(1) dict update | Slightly slower than flat file due to hash map update |
| Point read | O(1) hash + 1 disk read (33 bytes) | **10,000x faster** than flat file at 100K orders |
| Range query | O(N) full scan | Hash maps don't support ordered iteration |
| Index memory | ~64 bytes per key (Python dict) | 1M orders = 64MB, 100M = 6.4GB |
| Crash recovery | Full scan to rebuild | Or load hint file + scan recent |

## How It Works

```
Memory (RAM):                    Disk (data file):
┌──────────────────┐            ┌──────────┬──────────┬──────────┐
│ Hash Map         │            │ Order #1 │ Order #2 │ Order #3 │
│                  │            │ 33 bytes │ 33 bytes │ 33 bytes │
│ 1 → offset 0    │────────────▶ offset 0                       │
│ 2 → offset 33   │─────────────▶ offset 33                     │
│ 3 → offset 66   │──────────────▶ offset 66                    │
└──────────────────┘            └──────────┴──────────┴──────────┘

Lookup path: hash(order_id) → offset → pread(fd, 33, offset) → deserialize
```

### Hint File

On shutdown, dump the hash map to disk as packed `(order_id, offset)` pairs (16 bytes each). On restart, load this instead of scanning the entire data file.

## Production Depth

- **Bitcask** (Riak's storage engine): exactly this model. All keys in RAM, values in append-only log, hint files for fast restart. Limited to datasets where all keys fit in memory.
- **Redis**: keeps all data in memory (both keys and values). Persistence via AOF (append-only file) or RDB snapshots.
- **Memcached**: pure in-memory hash table, no persistence at all.

## Trade-offs

| Metric | Flat File (Ch01) | Hash Index (Ch02) |
|---|---|---|
| Write latency | O(1) | O(1) |
| Point lookup | O(N) | **O(1)** |
| Range query | O(N) | O(N) — no help |
| Space (disk) | N × 33B | N × 33B |
| Space (RAM) | 0 | N × 64B |
| Crash recovery | None needed | Rebuild or hint file |
| Ordered iteration | No | No |

## Bridge to Chapter 03

Hash indexes solved point lookups. But your product manager asks: "Show me all orders from the lunch rush (12pm-1pm today)." That's a range query. The hash index can't help — you're back to scanning everything.

You need a sorted data structure on disk that supports both point lookups AND range queries, and doesn't need to fit entirely in RAM. That's a B-tree.

```bash
python -m orderdb.ch03_btree
```
