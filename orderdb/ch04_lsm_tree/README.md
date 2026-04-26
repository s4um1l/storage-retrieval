# Chapter 04: LSM Trees & SSTables

## The Scene

Black Friday. QuickBite processes 50,000 orders in 4 hours. Your B-tree index handles reads perfectly — 3 page reads to find any order. But writes are the bottleneck. Each insert navigates the tree (3 random reads) then updates a leaf in place (1 random write). At peak, you're hitting 40,000 random I/Os per second. The SSD is at its IOPS limit.

What if writes were always sequential? What if inserting an order was as fast as appending to a flat file?

## How It Works

```
Write path:
  put(key, value) → Memtable (RAM, sorted)
                     │
                     ▼ when full
                  SSTable (disk, sorted, immutable)

Read path:
  get(key) → Memtable → SSTable_0 → SSTable_1 → ... → SSTable_N
             (newest)                                   (oldest)
             First match wins.

Compaction:
  [SST_0] + [SST_1] → merge-sort → [SST_merged]
  Reduces number of SSTables to check on reads.
```

### Memtable
In-memory sorted structure (sorted list with bisect). Writes are O(log N) in memory — no disk I/O at all. When it reaches a size threshold, flush to disk as an SSTable.

### SSTable (Sorted String Table)
Immutable file of sorted (key, value) pairs. Structure:
- **Data blocks**: 4096 bytes each, containing sorted entries
- **Index block**: maps first key of each data block to its file offset
- **Footer**: index offset + entry count + magic number

Lookups: binary search the index block, then scan one data block = 2 reads.

### Compaction
Merge multiple SSTables into one using k-way merge-sort. For duplicate keys, the newer entry wins. This is the same merge-sort used in external sorting — one of the most fundamental algorithms in database internals.

## Systems Constraints

| Metric | Value | Notes |
|---|---|---|
| Write | O(1) amortized | Memtable insert + occasional flush |
| Point read | O(L × log B) | L = levels, B = entries per block |
| Range query | O(L × log B + K) | Must merge results across levels |
| Write amplification | 10-30x | Each key rewritten during each compaction level |
| Read amplification | L-2L reads | Must check each level until found |
| Space amplification | ~1.1x | After compaction, minimal overhead |

## Production Depth

- **RocksDB** (Facebook): LSM tree with leveled compaction, bloom filters per SSTable, compression per block, column families for different access patterns
- **LevelDB** (Google): Original LSM implementation by Jeff Dean and Sanjay Ghemawat. Inspired RocksDB, Cassandra, and many others
- **Cassandra**: LSM-based, uses size-tiered compaction by default
- **HBase**: LSM on top of HDFS for distributed storage

All production LSM trees add: bloom filters (ch05), write-ahead log (ch06), compression, rate-limited compaction, and level-based organization.

## Trade-offs

| Metric | B-Tree (Ch03) | LSM Tree (Ch04) |
|---|---|---|
| Write latency | O(log N) random I/O | O(1) amortized |
| Read latency | O(log N), predictable | O(L), varies with compaction state |
| Range query | Excellent (leaf chain) | Good (merge across levels) |
| Write amplification | 1-2x | 10-30x (compaction) |
| Read amplification | 1x | L× (multiple SSTables) |
| Space amplification | ~1.5x | ~1.1x |
| Crash recovery | In-place updates | Lost memtable |

## Bridge to Chapter 05

The read path checks every SSTable until it finds the key. Most checks find nothing — the key isn't in that SSTable. We're reading data blocks from disk for no reason.

What if we could ask "is this key in this SSTable?" without reading the SSTable at all? A Bloom filter does exactly that: a compact in-memory structure that says "definitely not here" or "maybe here." It uses a few bits per key and zero disk I/O.

```bash
python -m orderdb.ch05_bloom_filter
```
