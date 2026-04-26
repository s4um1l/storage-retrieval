# Chapter 11: Synthesis — The Complete OrderDB

This is the capstone chapter. We compose every storage engine concept from
Chapters 00-10 into a single working engine and build a decision framework
for choosing the right approach for any workload.

## Architecture

```
                         +-----------+
                         |  Client   |
                         +-----+-----+
                               |
                          execute(op)
                               |
                    +----------+-----------+
                    |       OrderDB        |
                    |    (ch11 engine)     |
                    +----------+-----------+
                               |
              +----------------+----------------+
              |                |                |
        WRITE PATH        READ PATH       RANGE SCAN
              |                |                |
         +----v----+    +-----v------+   +-----v------+
         | WAL     |    | Memtable   |   | Memtable   |
         | (ch06)  |    | (ch04)     |   | (ch04)     |
         +----+----+    +-----+------+   +-----+------+
              |               |                |
         +----v----+    +-----v------+   +-----v------+
         |Memtable |    |Bloom Filter|   | SSTables   |
         | (ch04)  |    | (ch05)     |   | (ch04)     |
         +----+----+    +-----+------+   +-----+------+
              |               |
        (flush when     +-----v------+
         full)          | SSTables   |
              |         | (ch04)     |
         +----v----+    +------------+
         | SSTable |
         | + Bloom |
         +---------+
```

## Comparison Matrix

| Chapter | Structure | Write | Read | Range | Space |
|---------|-----------|-------|------|-------|-------|
| ch01 Flat File | Append log | O(1) | O(N) | O(N) | 1x |
| ch02 Hash Index | Hash table | O(1) | O(1)* | O(N) | Keys in RAM |
| ch03 B-Tree | Balanced tree | O(log N) | O(log N) | O(log N + k) | ~1.5x |
| ch04 LSM Tree | Memtable + SST | O(1) amort | O(log N)* | O(N)* | 1x + levels |
| ch05 Bloom Filter | Bit array | O(k) | O(k) | N/A | ~10 bits/key |
| ch06 WAL | Append log | O(1) | N/A | N/A | + WAL size |
| ch07 MVCC | Versioned store | Same + version overhead | Snapshot read | Snapshot range | N x versions |
| ch08 Sharding | Partitioned | O(1) routing | O(1) routing | Scatter-gather | Distributed |
| ch09 Replication | Copies | Leader write | Any replica | Any replica | N replicas |
| ch10 Query Planner | Optimizer | N/A | Picks best plan | Picks best plan | Plan cache |

\* = amortized or with caveats

## Decision Framework

```
                    What does your workload look like?
                                |
                    +-----------+-----------+
                    |                       |
              Read-heavy               Write-heavy
              (ratio >= 1)             (ratio < 1)
                    |                       |
              +-----+-----+          +-----+-----+
              |           |          |           |
         Range queries?  Point    Range queries?  Point
              |         only         |         only
              |           |          |           |
         +----+----+ +---+---+ +----+----+ +---+---+
         |         | |       | |         | |       |
       Large     Small  Hash   LSM+WAL  LSM  Append
       data?     data?  Index  +Bloom        +Hash
         |         |           |
     B-tree    B-tree     RocksDB
     +WAL      (SQLite)   Cassandra
     (Postgres)
```

### Mapping to Real Databases

| Database | Storage Engine | Key Chapters |
|----------|---------------|--------------|
| PostgreSQL | B-tree + WAL + MVCC | ch03, ch06, ch07 |
| MySQL/InnoDB | B-tree + WAL + MVCC | ch03, ch06, ch07 |
| SQLite | B-tree + WAL | ch03, ch06 |
| RocksDB | LSM + Bloom + WAL | ch04, ch05, ch06 |
| LevelDB | LSM + Bloom + WAL | ch04, ch05, ch06 |
| Cassandra | LSM + Bloom + WAL | ch04, ch05, ch06 |
| Redis | Hash table (in-memory) | ch02 |
| MongoDB (WiredTiger) | B-tree + WAL + MVCC | ch03, ch06, ch07 |
| CockroachDB | LSM (Pebble) + Raft | ch04, ch06, ch09 |
| TiDB | LSM (RocksDB) + Raft | ch04, ch06, ch09 |

## Configuration Profiles

OrderDB supports three tuning profiles:

- **write_heavy**: Large memtable (8192), relaxed bloom FP rate (5%), high compaction threshold (8)
- **read_heavy**: Small memtable (1024), tight bloom FP rate (0.1%), aggressive compaction (2)
- **balanced**: Middle ground (4096 memtable, 1% bloom FP, compaction at 4)

## Running

```bash
# Run the demo
python -m orderdb.ch11_synthesis

# Run tests
python -m pytest orderdb/ch11_synthesis/test_engine.py -v
```

## Further Reading

- *Designing Data-Intensive Applications* by Martin Kleppmann — the single best
  reference for understanding how all these pieces fit together.
- *Database Internals* by Alex Petrov — deep dive into storage engine internals,
  B-trees, LSM trees, and distributed database protocols.
- *The Log-Structured Merge-Tree (LSM-Tree)* by O'Neil et al. (1996) — the
  original LSM paper.
- *Modern B-Tree Techniques* by Graefe (2011) — comprehensive survey of B-tree
  variants used in practice.
- RocksDB Wiki (github.com/facebook/rocksdb/wiki) — practical LSM tuning guide.
- *Architecture of a Database System* by Hellerstein, Stonebraker, Hamilton —
  how query processing, storage, and concurrency fit together.
