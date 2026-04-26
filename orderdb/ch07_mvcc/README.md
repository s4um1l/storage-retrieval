# Chapter 07: MVCC — Multi-Version Concurrency Control

## The Scene

Friday night. QuickBite is running a flash sale. Thousands of customers are loading the menu while the owner updates prices in real time. With a single-version store, readers see torn state: some items at old prices, some at new. Or the database locks the entire menu during writes, and readers stall for hundreds of milliseconds.

MVCC solves this: keep multiple versions of each key. Each reader sees a consistent snapshot as of its start time. Writers never block readers. Readers never block writers.

## How It Works

```
Version chain for key "pizza":

    txn=5  value=$20  ← newest
    txn=3  value=$15
    txn=1  value=$12  ← oldest

Read rule:  txn T sees the latest version where version.txn_id <= T
Write rule: put(T, key, val) prepends a new version with txn_id = T
Delete:     prepends a tombstone version (is_deleted = True)
```

### Snapshot Isolation

```
Timeline:

  t1: put("pizza", $12)
  t2: begin_txn()          ← reader takes snapshot
  t3: put("pizza", $15)    ← writer updates price

  t2 reads "pizza" → $12   (version.txn_id=1 <= 2, visible)
  t3 reads "pizza" → $15   (version.txn_id=3 <= 3, visible)
```

The reader at t2 never sees the writer's update at t3. This is snapshot isolation: each transaction sees the database as of its start time.

### Garbage Collection

Without GC, version chains grow without bound. GC prunes versions that are no longer visible to any active transaction:

```
Before GC (oldest_active_txn = 8):
    txn=10  value=$20  ← keep (>= 8)
    txn=8   value=$18  ← keep (>= 8)
    txn=5   value=$15  ← keep (base version for txn 8)
    txn=3   value=$12  ← prune
    txn=1   value=$10  ← prune

After GC:
    txn=10  value=$20
    txn=8   value=$18
    txn=5   value=$15  ← oldest kept (base)
```

## Systems Constraints

| Metric | Value |
|---|---|
| Read cost | O(V) where V = versions per key (walk chain) |
| Write cost | O(1) prepend to chain |
| Space overhead | O(K x V) for K keys with avg V versions |
| GC cost | O(total versions) full scan |
| Snapshot consistency | Guaranteed (no torn reads) |

## Production Depth

- **PostgreSQL**: Full MVCC implementation. Each row has `xmin` (creating txn) and `xmax` (deleting txn). Readers check visibility against their snapshot. VACUUM is the GC process — if it falls behind, table bloat grows unbounded. "Transaction ID wraparound" is a critical failure mode if VACUUM can't keep up.

- **InnoDB (MySQL)**: Stores old versions in a separate "undo log" (rollback segment). The current row always has the latest version; readers reconstruct old versions by applying undo records backward. Purge thread acts as GC.

- **CockroachDB / Spanner**: MVCC with timestamp-ordered versions. Spanner uses TrueTime (GPS + atomic clocks) to assign globally consistent timestamps. CockroachDB uses hybrid logical clocks (HLC) for the same purpose without specialized hardware.

- **RocksDB (TimestampedDB)**: Supports user-defined timestamps on keys. Version chain is implicit in the LSM tree's sorted order. Compaction acts as GC.

- **SQLite**: Uses a simpler model — WAL mode gives snapshot isolation by letting readers see the database as of the last checkpoint, while the writer appends to the WAL.

## Trade-offs

| Metric | MVCC | Pessimistic Locking |
|---|---|---|
| Read blocking | Never | Blocked by writers |
| Write blocking | Never by readers | Blocked by readers |
| Consistency level | Snapshot isolation | Serializable |
| Storage overhead | Multiple versions per key | Single version |
| GC required | Yes (or unbounded bloat) | No |
| Complexity | Version chains + visibility | Lock manager + deadlock detection |
| Best for | Read-heavy workloads | Write-heavy with conflicts |

### When MVCC Hurts

- **Long-running transactions** pin old versions, preventing GC. A single forgotten open transaction can cause unbounded storage growth (the classic PostgreSQL bloat problem).
- **High write contention** on the same key builds long version chains. Readers must walk the chain to find their version — O(V) per read.
- **Write-write conflicts** still need resolution. Our simple model doesn't detect them; production systems use first-writer-wins or abort-and-retry.

## Bridge to Chapter 08

MVCC handles concurrency on a single node. But what happens when our data outgrows one machine? We need to split it across multiple nodes — sharding. How do you decide which shard gets which key? What happens when a shard gets too hot? How do you rebalance without downtime?

```bash
python -m orderdb.ch08_sharding
```
