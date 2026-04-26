"""Chapter 08 demo: Sharding — partitioning data across multiple nodes."""

import random
import time

from orderdb.shared.display import header, section, kv, table
from orderdb.ch08_sharding.engine import (
    HashPartitioner,
    RangePartitioner,
    ShardedStore,
)


def main() -> None:
    header("Chapter 08", "Sharding / Partitioning")

    print(
        "Monday lunch rush. QuickBite's single database node handled breakfast\n"
        "fine, but now Mumbai's office workers are placing 10,000 orders per\n"
        "minute. CPU is pegged, disk queue is 200 deep, latency is through\n"
        "the roof.\n"
        "\n"
        "Vertical scaling (bigger machine) buys time, not a solution. We need\n"
        "to split the data across multiple nodes — this is sharding.\n"
        "\n"
        "The question: how do we decide which shard gets which order?\n"
    )

    # ── Range Partitioning ──
    section("Range Partitioning")

    range_store = ShardedStore(RangePartitioner([1000, 2000, 3000]))

    print("Split points: [1000, 2000, 3000]")
    print("  Shard 0: order_id < 1000")
    print("  Shard 1: 1000 <= order_id < 2000")
    print("  Shard 2: 2000 <= order_id < 3000")
    print("  Shard 3: order_id >= 3000")
    print()

    random.seed(42)
    for i in range(4000):
        range_store.put(i, {"item": "biryani", "qty": random.randint(1, 5)})

    print("Inserted 4000 orders (IDs 0..3999):")
    for i, size in enumerate(range_store.shard_sizes()):
        kv(f"  Shard {i}:", f"{size} keys")

    print()
    print(
        "Range partitioning gives perfectly even shards when keys are\n"
        "uniformly distributed. But what if they aren't?\n"
    )

    # ── Hash Partitioning ──
    section("Hash Partitioning")

    hash_store = ShardedStore(HashPartitioner(4))

    for i in range(4000):
        hash_store.put(i, {"item": "biryani", "qty": random.randint(1, 5)})

    print("Hash partitioner with 4 shards, 4000 orders:")
    for i, size in enumerate(hash_store.shard_sizes()):
        pct = size / 4000 * 100
        kv(f"  Shard {i}:", f"{size} keys ({pct:.1f}%)")

    imbalance = hash_store.load_imbalance()
    kv("\n  Load imbalance:", f"{imbalance:.2f}x (1.0 = perfect)")
    print()
    print(
        "Hash partitioning distributes evenly regardless of key patterns.\n"
        "Trade-off: range scans must hit ALL shards (no locality).\n"
    )

    # ── Range vs Hash: Range Scan Cost ──
    section("Range Scan: Range vs Hash Partitioning")

    # Range scan: orders 500..1500
    range_results = range_store.scan(500, 1500)
    hash_results = hash_store.scan(500, 1500)

    kv("Range scan [500, 1500):", f"{len(range_results)} results")
    print(
        "  Range partition: only shards 0 and 1 have data in this range.\n"
        "  Hash partition: must scan ALL 4 shards and merge results.\n"
        "  Both return the same data, but range partition is more efficient.\n"
    )

    # ── Hot Spot Demo (Zipf) ──
    section("Hot Spot: Zipf Distribution on Range Partition")

    hot_store = ShardedStore(RangePartitioner([1000, 2000, 3000]))
    random.seed(123)

    # Zipf-like: most orders cluster in low IDs (popular restaurants)
    for _ in range(10_000):
        # Zipf: bias heavily toward low order IDs
        key = int(random.paretovariate(1.5)) % 4000
        hot_store.put(key, "order")

    print("10,000 Zipf-distributed operations on range-partitioned store:")
    for i, (size, ops) in enumerate(
        zip(hot_store.shard_sizes(), hot_store.ops_count)
    ):
        bar = "#" * (ops // 200)
        kv(f"  Shard {i}:", f"{ops:>5} ops  {bar}")

    sid, count = hot_store.hottest_shard()
    kv(f"\n  Hottest shard:", f"shard {sid} with {count} ops")
    kv("  Load imbalance:", f"{hot_store.load_imbalance():.1f}x")
    print()
    print(
        "Shard 0 is overwhelmed! Zipf distributions (common in real workloads)\n"
        "create hot spots with range partitioning. Hash partitioning avoids\n"
        "this but sacrifices range scan efficiency.\n"
    )

    # ── Reshard Cost ──
    section("Reshard: Moving to Hash Partitioning")

    # Build a store with range partitioning
    reshard_store = ShardedStore(RangePartitioner([5000, 10000]))
    for i in range(15_000):
        reshard_store.put(i, f"order_{i}")

    kv("Before reshard:", str(reshard_store))
    print(f"  Shard sizes: {reshard_store.shard_sizes()}")

    t0 = time.perf_counter()
    moved = reshard_store.reshard(HashPartitioner(4))
    elapsed_ms = (time.perf_counter() - t0) * 1000

    kv("\nAfter reshard:", str(reshard_store))
    print(f"  Shard sizes: {reshard_store.shard_sizes()}")
    kv("  Keys moved:", str(moved))
    kv("  Time:", f"{elapsed_ms:.1f} ms")
    print()
    print(
        "Resharding is expensive: every key must be read and re-routed.\n"
        "In production, this happens online with careful orchestration\n"
        "(double-writes, backfill, cutover) to avoid downtime.\n"
    )

    # ── Trade-offs ──
    section("Trade-offs: Range vs Hash Partitioning")

    table(
        ["Metric", "Range Partition", "Hash Partition"],
        [
            ["Distribution", "Depends on data", "Uniform"],
            ["Range scans", "Efficient (few shards)", "Expensive (all shards)"],
            ["Hot spots", "Likely with skew", "Rare"],
            ["Rebalancing", "Move split points", "Rehash everything"],
            ["Key ordering", "Preserved", "Lost"],
            ["Complexity", "Choose split points", "Choose hash + shard count"],
        ],
        col_width=22,
    )

    # ── Bridge ──
    section("Next: Chapter 09 -- Replication")
    print(
        "Sharding splits data for capacity, but each shard is a single\n"
        "point of failure. If shard 2 dies, all orders in that range are\n"
        "gone.\n"
        "\n"
        "Replication copies each shard's data to multiple nodes. But now\n"
        "we face new questions: how do replicas stay in sync? What happens\n"
        "when a replica falls behind? Leader-follower or leaderless?\n"
        "\n"
        "Run: python -m orderdb.ch09_replication\n"
    )


if __name__ == "__main__":
    main()
