# Chapter 03: B-Tree Indexing — Sorted, Balanced, On Disk

## The Scene

Your hash index handles 100,000 point lookups per second. But the product manager asks: "Show me all orders from the lunch rush — noon to 1pm today." Your hash index can't help. `hash(12:00)` and `hash(12:01)` land in unrelated buckets. You're back to scanning the entire file.

You need a **sorted** index. One where "all keys between A and B" is a fast operation. And it needs to live on disk — 10GB of orders won't fit in RAM.

The B-tree is the answer. It's the data structure behind every relational database index (PostgreSQL, MySQL, SQLite, Oracle, SQL Server). It's been the dominant index structure since 1972.

## Systems Constraints

| Metric | Value | Notes |
|---|---|---|
| Point lookup | O(log_M N) page reads | M = branching factor (~340 for 4KB pages) |
| Range query | O(log_M N + K/M) pages | K = number of results |
| Insert | O(log_M N) random I/Os | Read path + write leaf (+ possible splits) |
| Height for 1M keys | 2-3 levels | log_340(1M) ≈ 2.4 |
| Height for 1B keys | 3-4 levels | log_340(1B) ≈ 3.5 |
| Write amplification | 4-6x | Read path down + write back up on split |
| Space amplification | ~1.5x | Nodes are ~67% full on average |

## How It Works

```
                    ┌──────────┐
                    │ Root     │        Height = 3
                    │ [50, 100]│        3 page reads per lookup
                    └─┬──┬──┬──┘
                  ┌───┘  │  └────┐
           ┌──────▼─┐ ┌──▼───┐ ┌─▼──────┐
           │ [20,35]│ │[70,85]│ │[120,140]│
           └┬──┬──┬─┘ └┬���─┬──┘ └┬───┬──┬─┘
            │  │  │     │  │     │   │  │
Leaves:    [1..20] [21..35] ... linked list for range scans
```

Each node is one 4096-byte disk page. Internal nodes hold keys and child page pointers. Leaf nodes hold keys and data file offsets, plus a `next_leaf` pointer for range scans.

### Page Split

When a leaf is full (255 entries) and we insert:
1. Split the leaf into two half-full nodes
2. Promote the middle key to the parent
3. If the parent is also full, split it too (recursive up to root)
4. If the root splits, create a new root (tree grows one level taller)

## Production Depth

- **PostgreSQL**: B-tree is the default index type. Uses 8KB pages, WAL for crash safety, concurrent access via Lehman & Yao's algorithm (right-link pointers on every level for lock-free readers)
- **SQLite**: B-tree is the only index type. Table data is stored IN the B-tree leaves (clustered index)
- **InnoDB (MySQL)**: Clustered B-tree (primary key index holds row data). Secondary indexes store primary key as value, requiring a second lookup
- **All of them** use buffer pools to cache frequently-accessed pages in RAM, making the top 1-2 levels essentially free

## Trade-offs

| Metric | Flat File | Hash Index | B-Tree |
|---|---|---|---|
| Point lookup | O(N) | O(1) | O(log N) |
| Range query | O(N) | O(N) | **O(log N + K)** |
| Write | O(1) sequential | O(1) sequential | O(log N) **random** |
| Disk space extra | 0 | 0 | ~50% of data |
| RAM needed | 0 | All keys | Only root (cached) |
| Ordered iteration | No | No | **Yes** |

## Bridge to Chapter 04

B-trees give us sorted access and efficient range queries. But every write is a **random I/O**: find the leaf, rewrite the page in place. During the dinner rush at 10,000 orders/second, that's 40,000+ random I/Os. SSDs max out at ~100K IOPS.

What if we could get sorted access with **sequential** writes? Buffer writes in memory, then flush them as a sorted run to disk. Merge sorted runs in the background. That's an LSM tree.

```bash
python -m orderdb.ch04_lsm_tree
```
