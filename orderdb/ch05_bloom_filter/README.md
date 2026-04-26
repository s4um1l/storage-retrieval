# Chapter 05: Bloom Filters — Probabilistic Membership Test

## The Scene

Your LSM tree's write performance is excellent. But read performance is unpredictable. A lookup for an existing key is fast (found in the first SSTable). A lookup for a non-existent key is painfully slow — it checks every SSTable, reading 2 disk blocks each, finding nothing.

At lunch rush, 30% of order status checks are for orders that haven't been placed yet (customers refreshing before confirming). Each miss reads 24 disk blocks across 12 SSTables. You're burning IOPS on nothing.

What if each SSTable had a tiny in-memory structure that could say "this key is definitely not here"? Zero disk I/O for definite misses. That's a Bloom filter.

## How It Works

```
Add key 42:
  h1(42) = 3   →  [0,0,0,1,0,0,0,0,0,0,0,0,0,0,0,0]
  h2(42) = 7   →  [0,0,0,1,0,0,0,1,0,0,0,0,0,0,0,0]
  h3(42) = 11  →  [0,0,0,1,0,0,0,1,0,0,0,1,0,0,0,0]

Query key 42: positions 3,7,11 → all 1 → "maybe yes" ✓
Query key 99: positions 2,5,8 → bit 2 is 0 → "definitely no" ✓
Query key 17: positions 3,7,9 → all 1 (by coincidence) → "maybe yes" → FALSE POSITIVE
```

### Optimal Parameters

Given n items and desired false positive rate p:
- **m** = -n × ln(p) / (ln 2)² bits
- **k** = (m/n) × ln 2 hash functions
- At p = 1%: ~10 bits per key, 7 hash functions
- At p = 0.1%: ~14 bits per key, 10 hash functions

### Double Hashing

Instead of k independent hash functions, we use double hashing:
h_i(key) = (h1(key) + i × h2(key)) mod m

Kirsch & Mitzenmacher (2006) proved this is as good as k independent hashes.

## Systems Constraints

| Metric | Value |
|---|---|
| Memory per key | ~10 bits (at 1% FP rate) |
| Memory for 1M keys | ~1.2 MB |
| Lookup time | O(k) hash computations, O(1) memory |
| False negative rate | 0% (guaranteed) |
| False positive rate | configurable (typically 1%) |

## Production Depth

- **RocksDB**: Bloom filter per SSTable, configurable bits per key. Default 10 bits/key. Stored in SSTable metadata block.
- **Cassandra**: Per-SSTable Bloom filters with configurable FP rate per table. Crucial for its LSM-based storage.
- **LevelDB**: Bloom filter policy with configurable bits per key.
- **HBase**: Bloom filters at row or row+column level.

All production implementations use Bloom filters primarily to avoid unnecessary disk reads during point lookups on LSM trees.

## Trade-offs

| Metric | Without Bloom | With Bloom |
|---|---|---|
| Miss (key not found) | Check ALL SSTables | Skip most (filter says no) |
| Hit (key found) | Same | Same + k hash ops (negligible) |
| Memory | 0 | ~10 bits per key |
| Correctness | Perfect | May read SSTable unnecessarily (FP) |
| False negatives | N/A | Never (guaranteed) |

## Bridge to Chapter 06

We've optimized reads with Bloom filters and writes with LSM trees. But there's a critical gap: **crash safety**. The memtable lives in RAM. If the process crashes, all unflushed writes are lost. A Write-Ahead Log (WAL) fixes this.

```bash
python -m orderdb.ch06_wal
```
