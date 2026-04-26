# Chapter 01: Flat File Storage — Append-Only, Full Scan

## The Scene

QuickBite launches. Orders trickle in — a hundred a day. You implement the simplest possible storage: serialize each order and append it to a file.

For the first week, everything is fast. `find_by_id` returns instantly because there are only a few hundred records to scan. Your CTO is happy.

Then a popular restaurant chain onboards. Then another. By month two, you have 500,000 orders. A customer complains their order status page takes 12 seconds to load. By Black Friday, at 1 million orders, a single lookup takes 47 seconds. Every query reads the entire file.

## Systems Constraints

| Metric | Value | Why it matters |
|---|---|---|
| Write: append one order | O(1), ~33 bytes sequential write | Fastest possible write — just extend the file |
| Read: find by ID | O(N), scans all records | Must check every record until found |
| Read: range query | O(N), scans all records | No ordering, can't stop early |
| I/O per lookup | N × 33 bytes / 4096 = N/124 pages | At 1M orders: ~8,065 page reads |
| Time per lookup (SSD) | N/124 × 100μs | At 1M orders: ~0.8 seconds |
| Read amplification | N × 33 / 33 = N | Read N records to find 1 |
| Space amplification | 1.0 | No overhead at all |

## How It Works

```
File layout:
┌──────────┬──────────┬──────────┬──────────┬─────┐
│ Order #1 │ Order #2 │ Order #3 │ Order #4 │ ... │
│ 33 bytes │ 33 bytes │ 33 bytes │ 33 bytes │     │
└──────────┴──────────┴──────────┴──────────┴─────┘
 offset 0   offset 33  offset 66  offset 99

Write: serialize → append to end
Read:  start at offset 0 → read PAGE_SIZE → extract records → repeat
```

The one optimization: **page-buffered reads**. Instead of reading 33 bytes at a time (one syscall per record), we read 4096 bytes at a time and extract ~124 records from each chunk. Same O(N) complexity, but 124x fewer syscalls.

## Production Depth

- **SQLite WAL mode** starts with a similar append-only approach for writes, but adds indexes for reads
- **Apache Kafka** is essentially a flat file (log) optimized for sequential append and sequential read — it works because Kafka's access pattern is always "read forward from offset," never "find by key"
- **CSV/TSV files** used in data pipelines are flat files — tools like `awk` and `grep` do full scans because there's no index

## Trade-offs vs Nothing (Baseline)

| Metric | Flat File |
|---|---|
| Write latency | O(1) — best possible |
| Point lookup | O(N) — worst possible |
| Range query | O(N) — worst possible |
| Space overhead | 0 — best possible |
| Crash safety | Partial write risk |
| Complexity | Minimal |

## Bridge to Chapter 02

Finding one order among a million requires reading them all. We need a shortcut — a data structure that maps `order_id → file offset` so we can jump directly to the right location.

The simplest such structure: a hash map in memory. One hash computation, one disk read. O(1) lookup. That's a **hash index** — Chapter 02.

```bash
python -m orderdb.ch02_hash_index
```
