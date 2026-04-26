# Chapter 08: Sharding / Partitioning

## The Scene

Monday lunch rush. QuickBite's single database node handled breakfast fine, but now Mumbai's office workers are placing 10,000 orders per minute. CPU is pegged, disk queue is 200 deep, p99 latency is through the roof.

Vertical scaling (bigger machine) buys time, not a solution. We need to split the data across multiple nodes. Each node holds a subset of the data — a shard (also called a partition). Writes and reads are routed to the shard that owns the key.

The question: how do we decide which shard gets which order?

## How It Works

### Range Partitioning

Divide the key space into contiguous ranges using split points:

```
Split points: [1000, 2000, 3000]

  Shard 0: order_id < 1000        → breakfast orders
  Shard 1: 1000 <= order_id < 2000 → mid-morning
  Shard 2: 2000 <= order_id < 3000 → lunch rush
  Shard 3: order_id >= 3000        → afternoon
```

Range partitioning preserves key ordering. A range scan like "all orders 500..1500" only touches shards 0 and 1 — the rest can be skipped.

### Hash Partitioning

Apply a hash function to the key and take modulo num_shards:

```
shard_id = hash(order_id) % 4

  order 1042 → hash → shard 2
  order 1043 → hash → shard 0
  order 1044 → hash → shard 3
  order 1045 → hash → shard 1
```

Hash partitioning destroys key ordering but distributes load uniformly regardless of key patterns. Sequential keys (1042, 1043, 1044) end up on different shards.

### Hot Spots

With range partitioning, skewed workloads create hot spots. If most orders have low IDs (Zipf distribution — common in real systems), shard 0 gets hammered while other shards sit idle:

```
Zipf workload on range partition (10,000 ops):

  Shard 0: ████████████████████████████  7,200 ops  ← HOT
  Shard 1: ████                          1,400 ops
  Shard 2: ██                              900 ops
  Shard 3: █                               500 ops

Load imbalance: 2.9x
```

Hash partitioning avoids this: the hash function scatters adjacent keys across shards.

### Resharding

When you need to change the partitioning scheme (e.g., adding shards for capacity), every key must be re-routed:

```
Before: RangePartitioner([5000, 10000])  →  3 shards
After:  HashPartitioner(4)               →  4 shards

  Read all 15,000 keys
  Re-insert into new shard layout
  Keys moved: 15,000
```

Resharding is expensive. In production, it is done online with careful orchestration: double-writes, backfill, cutover. Our implementation does a full stop-the-world migration.

## Systems Constraints

| Metric | Value |
|---|---|
| Put/Get cost | O(1) routing + O(1) in-shard lookup |
| Range scan (range partition) | O(S) shards touched, where S << N |
| Range scan (hash partition) | O(N) must scan all shards |
| Reshard cost | O(K) where K = total keys (full migration) |
| Hot spot risk (range) | High with skewed data |
| Hot spot risk (hash) | Low (uniform distribution) |

## Production Depth

- **DynamoDB**: Uses consistent hashing (a refinement of hash partitioning). Each partition handles up to 3,000 read or 1,000 write capacity units. When a partition gets hot, DynamoDB automatically splits it (adaptive capacity). Sort keys within a partition enable efficient range scans within a partition key.

- **Cassandra**: Consistent hashing with virtual nodes (vnodes). Each physical node owns multiple token ranges. Adding a node rebalances by stealing token ranges from existing nodes. The partitioner (Murmur3) hashes the partition key; the clustering key provides ordering within a partition.

- **PostgreSQL (Citus)**: Declarative sharding via `CREATE TABLE ... PARTITION BY HASH(col)` or `PARTITION BY RANGE(col)`. Citus extension distributes partitions across nodes. Range partitions are common for time-series data (one partition per month).

- **MongoDB**: Supports both range and hash shard keys. The balancer process moves chunks between shards when imbalance exceeds a threshold. Choosing the right shard key is critical — a bad choice (e.g., monotonically increasing `_id`) creates a "last shard" hot spot.

- **Vitess (YouTube's MySQL sharding)**: Application-level sharding for MySQL. VSchema defines which column is the shard key. Resharding (splitting or merging shards) uses VReplication to stream changes to new shards while serving traffic.

- **CockroachDB / Spanner**: Automatic range-based sharding. Data is split into ranges (~512 MB each). Ranges split and merge automatically. The system rebalances ranges across nodes to maintain even load. No manual shard key selection needed.

## Trade-offs

| Metric | Range Partition | Hash Partition |
|---|---|---|
| Distribution | Depends on data | Uniform |
| Range scans | Efficient (few shards) | Expensive (all shards) |
| Hot spots | Likely with skew | Rare |
| Rebalancing | Move split points | Rehash everything |
| Key ordering | Preserved | Lost |
| Complexity | Choose split points | Choose hash + shard count |

### When Sharding Hurts

- **Cross-shard queries**: A query touching multiple shards requires scatter-gather. JOINs across shards are expensive or impossible in many systems.
- **Cross-shard transactions**: Distributed transactions (2PC) add latency and complexity. Many sharded systems avoid them entirely.
- **Reshard cost**: Adding or removing shards requires migrating data. Consistent hashing minimizes this (only ~1/N keys move), but it is still operationally complex.
- **Operational complexity**: Each shard is a separate database to monitor, back up, and maintain. N shards means N times the operational burden.

## Bridge to Chapter 09

Sharding splits data for capacity, but each shard is a single point of failure. If shard 2 dies, all orders in that range are gone. Replication copies each shard's data to multiple nodes. But now we face new questions: how do replicas stay in sync? What happens when a replica falls behind? Leader-follower or leaderless?

```bash
python -m orderdb.ch09_replication
```
