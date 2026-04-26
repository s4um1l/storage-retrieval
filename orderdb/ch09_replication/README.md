# Chapter 09: Replication

## The Scene

Saturday morning, 11 AM. QuickBite's busiest brunch hour. The shard holding all West Coast orders runs on a single machine. That machine's SSD dies. Instantly, every West Coast customer sees "orders unavailable." The on-call engineer's phone lights up. Recovery takes 47 minutes — an eternity in the restaurant business.

One machine = one point of failure. The fix: keep copies of the data on multiple machines. This is **replication**.

## Why Replicate?

1. **Fault tolerance** — if one node dies, others keep serving.
2. **Read scaling** — spread read traffic across replicas.
3. **Latency** — place replicas closer to users geographically.

The fundamental challenge: keeping replicas in sync when data changes.

## Leader-Follower Replication

The simplest model. One node is the **leader** (primary/master). All writes go to the leader. The leader streams changes to **followers** (replicas/secondaries) via a **replication log**.

```
         ┌──────────┐
   write │  Leader  │ read (strong)
   ─────>│  node    │<─────
         └────┬─────┘
              │ replication log
     ┌────────┼────────┐
     ▼        ▼        ▼
┌─────────┐ ┌─────────┐ ┌─────────┐
│Follower │ │Follower │ │Follower │  read (stale)
│   0     │ │   1     │ │   2     │<─────
└─────────┘ └─────────┘ └─────────┘
```

### How the replication log works

```
Leader writes:
  seq=1  PUT order:1001 = {pizza, $24}
  seq=2  PUT order:1002 = {burger, $8}
  seq=3  PUT order:1003 = {soda, $12}

Follower-0 offset: 2  (has consumed seq 1-2, lag = 1)
Follower-1 offset: 3  (fully caught up, lag = 0)
Follower-2 offset: 0  (hasn't started replicating, lag = 3)
```

Each follower maintains an **offset** into the log — the sequence number of the last entry it has applied. The **lag** is the difference between the log tip and the follower's offset.

### Replication lag

When a follower falls behind, reads from that follower return stale data:

```
Timeline:
  t=0  Leader: price:pizza = $12     Follower: price:pizza = $12
  t=1  Leader: price:pizza = $15     Follower: price:pizza = $12  (lag=1)
  t=2  Leader: price:pizza = $18     Follower: price:pizza = $12  (lag=2)

Customer reading from follower sees $12. Leader has $18.
This is "eventual consistency" — the follower WILL catch up, eventually.
```

### Failover

When the leader dies, a follower must be promoted. This is the hardest part of leader-follower replication:

1. **Detect** the leader is down (heartbeat timeout)
2. **Elect** a new leader (the follower with the smallest lag)
3. **Reconfigure** clients to write to the new leader
4. **Handle** the old leader's unreplicated writes if it comes back

Split-brain (two nodes think they're the leader) is the nightmare scenario.

## Quorum Replication

Instead of one leader, write to **multiple** nodes simultaneously. Use voting to ensure consistency.

```
N = 5 nodes
W = 3 (write quorum — need 3 acks to confirm a write)
R = 3 (read quorum — need 3 responses to confirm a read)

W + R = 6 > 5 = N  →  overlap guaranteed

Write "order:2001":
  node-0: ✓ ack
  node-1: ✓ ack
  node-2: ✓ ack    ← 3 acks = W met, write succeeds
  node-3: ✗ down
  node-4: ✓ ack

Read "order:2001":
  node-0: v=5 "order:2001"
  node-1: v=5 "order:2001"
  node-2: v=5 "order:2001"  ← 3 responses, highest version wins
  node-3: ✗ down
  node-4: v=5 "order:2001"
```

### Why W + R > N works

If you write to W nodes and read from R nodes, and W + R > N, then the write set and read set **must overlap** by at least one node. That overlapping node has the latest version, so the read always finds it.

```
N = 5 nodes: [0] [1] [2] [3] [4]

Write set (W=3):  [0] [1] [2]
Read set  (R=3):        [2] [3] [4]
                         ↑
                    overlap node — has the latest write
```

### Tuning quorum knobs

| N | W | R | W+R | Strategy | Trade-off |
|---|---|---|-----|----------|-----------|
| 3 | 3 | 1 | 4 | Write-all, read-one | Strong writes, fastest reads |
| 3 | 2 | 2 | 4 | Classic majority | Balanced |
| 3 | 1 | 3 | 4 | Write-one, read-all | Fastest writes, slow reads |
| 5 | 3 | 3 | 6 | Majority of 5 | Tolerates 2 node failures |
| 5 | 4 | 2 | 6 | Strong writes | Good for write-heavy with fast reads |

**Higher W** = stronger write durability, higher write latency.
**Higher R** = fresher reads, higher read latency.

## Production Systems

### PostgreSQL Streaming Replication

PostgreSQL uses leader-follower with a Write-Ahead Log (WAL):

```
Primary (leader):
  1. Client sends INSERT
  2. Write to WAL (on disk)
  3. Apply to heap/indexes
  4. Stream WAL records to standby

Standby (follower):
  1. Receive WAL records
  2. Write to local WAL (on disk)
  3. Apply (replay) to local heap/indexes
  4. Ready to serve read queries

Synchronous mode:
  Primary waits for standby to confirm WAL write before acking client.
  Zero data loss, but higher write latency.

Asynchronous mode:
  Primary acks client immediately after local WAL write.
  Lower latency, but standby may lose recent writes if primary dies.
```

Key configuration:
- `synchronous_commit = on/off` — sync vs async
- `max_wal_senders` — how many standbys can connect
- `hot_standby = on` — allow read queries on standby

### MySQL Group Replication

MySQL's group replication uses a Paxos-based consensus protocol:

```
Group of 3 nodes (multi-primary or single-primary mode):

  1. Client writes to any node
  2. Node proposes the transaction to the group
  3. All nodes vote (certify no conflicts)
  4. If majority agrees → commit on all nodes
  5. If conflict detected → abort on the proposing node

Certification-based conflict detection:
  Each transaction carries a "write set" (the rows it modified).
  If two concurrent transactions have overlapping write sets,
  the later one is aborted (first-committer wins).
```

This is stronger than simple leader-follower: every committed transaction is on a majority of nodes immediately.

### Raft Consensus

Raft is a consensus algorithm used by etcd, CockroachDB, and TiKV. It guarantees that a majority of nodes agree on every write.

```
Raft roles:
  Leader    — accepts client writes, replicates log entries
  Follower  — replicates from leader, votes in elections
  Candidate — trying to become leader

Write flow:
  1. Client sends write to leader
  2. Leader appends to its log
  3. Leader sends AppendEntries RPC to all followers
  4. Followers append to their logs, send ack
  5. Once majority ack → leader commits, responds to client
  6. Leader notifies followers to commit

Leader election:
  If a follower doesn't hear from the leader within a random timeout,
  it becomes a candidate, increments its term, and requests votes.
  A candidate needs a majority of votes to become leader.
  The randomized timeout prevents split votes.
```

Raft properties:
- **Leader completeness**: a committed entry is present on all future leaders.
- **Log matching**: if two logs have an entry with the same index and term, all preceding entries are identical.
- **Linearizable reads**: can be achieved by leader confirming it's still the leader (read index or lease).

## Consistency Models

| Model | Guarantee | Example |
|-------|-----------|---------|
| **Linearizable** | All ops appear in a single global order | Raft with read-index |
| **Sequential** | Each client's ops are in order | Single leader |
| **Causal** | Causally related ops are ordered | Vector clocks |
| **Eventual** | All replicas converge eventually | Async leader-follower |

Stronger consistency = higher latency, lower availability during partitions.

## Systems Constraints

| Metric | Value |
|--------|-------|
| Leader-follower write cost | O(1) leader + async fan-out |
| Quorum write cost | O(W) synchronous RPCs |
| Quorum read cost | O(R) synchronous RPCs |
| Failover time (leader-follower) | Seconds to minutes |
| Failover time (quorum) | Sub-second (Raft election) |
| Replication lag (async) | Milliseconds to seconds |
| Replication lag (sync) | Zero (at cost of latency) |

## Trade-offs

| | Leader-Follower | Quorum |
|---|---|---|
| **Write path** | Leader only | W of N nodes |
| **Read scaling** | Followers (stale reads) | R of N nodes (fresh reads) |
| **Consistency** | Eventual (async) or strong (sync) | Tunable via W and R |
| **Failover** | Manual or orchestrated promotion | Automatic (consensus) |
| **Complexity** | Simple (log shipping) | Complex (voting, version resolution) |
| **Latency** | Low writes (1 node) | Higher writes (wait for W) |
| **Use cases** | Read-heavy: MySQL, PostgreSQL | Write-heavy: Cassandra, DynamoDB |

## Key Takeaways

1. **Replication is about copies, not splitting** — every replica has the full dataset (contrast with sharding, which splits it).
2. **Leader-follower is simple but fragile** — failover is the hard part.
3. **Quorum math (W + R > N) is elegant** — it turns consistency into arithmetic.
4. **There is no free lunch** — stronger consistency costs more latency and availability.
5. **Real systems combine approaches** — CockroachDB uses Raft (quorum) for consensus but leader-based optimization for reads.

## Running

```bash
# Run the demo
python -m orderdb.ch09_replication

# Run the tests
python -m pytest orderdb/ch09_replication/test_engine.py -v

# Open the visualization
open orderdb/ch09_replication/visual.html
```
