"""Chapter 09 demo: Replication — leader-follower, quorum, and trade-offs."""

from orderdb.shared.display import header, section, kv, table
from orderdb.ch09_replication.engine import (
    LeaderFollowerCluster,
    QuorumCluster,
)


def main() -> None:
    header("Chapter 09", "Replication")

    print(
        "Saturday morning, 11 AM. QuickBite's busiest brunch hour. The shard\n"
        "holding all West Coast orders runs on a single machine. That machine's\n"
        "SSD dies. Instantly, every West Coast customer sees 'orders unavailable'.\n"
        "The on-call engineer's phone lights up. Recovery takes 47 minutes.\n"
        "\n"
        "One machine = one point of failure. The fix: keep copies of the data\n"
        "on multiple machines. This is replication.\n"
    )

    # ── Leader-Follower ──
    section("Leader-Follower Replication")

    print(
        "One node (the leader) accepts all writes. It streams changes to\n"
        "follower nodes via a replication log. Followers serve read traffic\n"
        "but may lag behind the leader.\n"
    )

    cluster = LeaderFollowerCluster(num_followers=3)

    # Write some orders
    orders = [
        ("order:1001", {"item": "pizza", "qty": 2, "total": 24}),
        ("order:1002", {"item": "burger", "qty": 1, "total": 8}),
        ("order:1003", {"item": "soda", "qty": 4, "total": 12}),
        ("order:1004", {"item": "wings", "qty": 3, "total": 27}),
        ("order:1005", {"item": "fries", "qty": 2, "total": 8}),
    ]

    for key, val in orders:
        cluster.write(key, val)

    kv("Orders written to leader:", str(cluster.log_length))
    kv("Leader reads order:1001:", str(cluster.read("order:1001")))

    print()
    print("Before replication, followers see nothing:")
    for i in range(cluster.num_followers):
        result = cluster.read("order:1001", from_follower=True, follower_id=i)
        kv(f"  follower-{i} reads order:1001:", str(result))
        kv(f"  follower-{i} lag:", f"{cluster.get_lag(i)} ops behind")

    # Partial replication — simulate lag
    print()
    print("Replicate 3 of 5 entries to follower-0, all to follower-1, none to follower-2:")
    cluster.replicate(follower_id=0, max_entries=3)
    cluster.replicate(follower_id=1)

    for i in range(cluster.num_followers):
        result = cluster.read("order:1001", from_follower=True, follower_id=i)
        kv(f"  follower-{i} reads order:1001:", str(result))
        kv(f"  follower-{i} lag:", f"{cluster.get_lag(i)} ops behind")

    # ── Replication Lag ──
    section("Replication Lag in Action")

    lag_cluster = LeaderFollowerCluster(num_followers=1)
    lag_cluster.write("price:pizza", 12)
    lag_cluster.replicate()  # follower caught up

    lag_cluster.write("price:pizza", 15)  # leader updates
    lag_cluster.write("price:pizza", 18)  # leader updates again

    leader_val = lag_cluster.read("price:pizza")
    follower_val = lag_cluster.read("price:pizza", from_follower=True, follower_id=0)

    kv("Leader sees price:pizza:", f"${leader_val}")
    kv("Follower sees price:pizza:", f"${follower_val}")
    kv("Follower lag:", f"{lag_cluster.get_lag(0)} ops behind")

    print()
    print(
        "The customer reading from the follower sees $12 while the leader\n"
        "already has $18. This is eventual consistency: the follower will\n"
        "catch up, but there's a window where reads are stale.\n"
    )

    lag_cluster.replicate()
    follower_val = lag_cluster.read("price:pizza", from_follower=True, follower_id=0)
    kv("After replication, follower sees:", f"${follower_val}")
    kv("Follower lag:", f"{lag_cluster.get_lag(0)} ops")

    # ── Quorum ──
    section("Quorum Replication")

    print(
        "Instead of one leader, spread writes across multiple nodes.\n"
        "Require W acks for writes, R responses for reads.\n"
        "If W + R > N, at least one node in every read overlaps with\n"
        "every write — guaranteeing freshness.\n"
    )

    qcluster = QuorumCluster(num_nodes=5, write_quorum=3, read_quorum=3)

    kv("Nodes (N):", "5")
    kv("Write quorum (W):", "3")
    kv("Read quorum (R):", "3")
    kv("W + R:", f"6 > 5 = N  (overlap guaranteed)")
    print()

    qcluster.write("order:2001", {"item": "nachos", "qty": 1, "total": 7})
    qcluster.write("order:2002", {"item": "tacos", "qty": 3, "total": 15})

    kv("Read order:2001:", str(qcluster.read("order:2001")))
    kv("Read order:2002:", str(qcluster.read("order:2002")))

    # Kill a node
    print()
    print("Kill node-4:")
    qcluster.nodes[4].kill()
    kv("Alive nodes:", str(qcluster.alive_count()))
    ok = qcluster.write("order:2003", {"item": "burrito", "qty": 2, "total": 18})
    kv("Write order:2003 (4 alive, W=3):", "OK" if ok else "FAILED")
    kv("Read order:2003:", str(qcluster.read("order:2003")))

    # Kill another
    print()
    print("Kill node-3 too:")
    qcluster.nodes[3].kill()
    kv("Alive nodes:", str(qcluster.alive_count()))
    ok = qcluster.write("order:2004", {"item": "salad", "qty": 1, "total": 9})
    kv("Write order:2004 (3 alive, W=3):", "OK" if ok else "FAILED")

    print()
    print("Kill node-2:")
    qcluster.nodes[2].kill()
    kv("Alive nodes:", str(qcluster.alive_count()))
    ok = qcluster.write("order:2005", {"item": "soup", "qty": 1, "total": 6})
    kv("Write order:2005 (2 alive, W=3):", "OK" if ok else "FAILED")
    print()
    print(
        "With only 2 of 5 nodes alive, writes fail because we can't reach\n"
        "the write quorum of 3. The cluster chose consistency over availability.\n"
    )

    # ── Consistency vs Availability ──
    section("Consistency vs Availability")

    print(
        "The CAP theorem says: in a network partition, you can have either\n"
        "Consistency (all nodes see the same data) or Availability (every\n"
        "request gets a response), but not both.\n"
    )

    print("Tuning quorum knobs:\n")
    configs = [
        (3, 3, 1, "W=all, R=1", "Strong writes, fast reads"),
        (3, 2, 2, "W=2, R=2", "Balanced (classic majority)"),
        (3, 1, 3, "W=1, R=all", "Fast writes, strong reads"),
        (5, 3, 3, "W=3, R=3", "Tolerates 2 failures"),
        (5, 4, 2, "W=4, R=2", "Strong writes, read 2 of 5"),
    ]

    table(
        ["N", "W", "R", "W+R", "Config", "Trade-off"],
        [
            [str(n), str(w), str(r), str(w + r), name, desc]
            for n, w, r, name, desc in configs
        ],
        col_width=16,
    )

    # ── Trade-offs ──
    section("Trade-offs: Leader-Follower vs Quorum")

    table(
        ["Metric", "Leader-Follower", "Quorum"],
        [
            ["Write path", "Leader only", "W of N nodes"],
            ["Read scaling", "Followers (stale)", "R of N nodes (fresh)"],
            ["Consistency", "Eventual", "Tunable (W+R>N)"],
            ["Failover", "Promote follower", "Automatic (quorum)"],
            ["Complexity", "Simple log shipping", "Version resolution"],
            ["Latency", "Low (1 node write)", "Higher (wait for W)"],
            ["Use case", "Read-heavy (MySQL)", "Write-heavy (Dynamo)"],
        ],
        col_width=22,
    )

    # ── Bridge ──
    section("Next: Chapter 10 — Transactions")
    print(
        "Replication keeps our data safe across machines. But what happens\n"
        "when a single operation spans multiple keys or multiple nodes?\n"
        "We need transactions: atomic groups of reads and writes that either\n"
        "all succeed or all fail.\n"
        "\n"
        "How do distributed transactions work? What is two-phase commit?\n"
        "What are the trade-offs between strict serializability and performance?\n"
        "\n"
        "Run: python -m orderdb.ch10_transactions\n"
    )


if __name__ == "__main__":
    main()
