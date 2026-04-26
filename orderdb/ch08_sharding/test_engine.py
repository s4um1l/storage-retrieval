"""Tests for Chapter 08: Sharded Store with range and hash partitioning."""

from orderdb.ch08_sharding.engine import (
    HashPartitioner,
    RangePartitioner,
    Shard,
    ShardedStore,
)


# ── Range Partitioning ──


class TestRangePartitioner:
    def test_routes_below_first_split(self) -> None:
        p = RangePartitioner([100, 200, 300])
        assert p.shard_for(50) == 0

    def test_routes_between_splits(self) -> None:
        p = RangePartitioner([100, 200, 300])
        assert p.shard_for(150) == 1
        assert p.shard_for(250) == 2

    def test_routes_above_last_split(self) -> None:
        p = RangePartitioner([100, 200, 300])
        assert p.shard_for(400) == 3

    def test_boundary_goes_to_higher_shard(self) -> None:
        p = RangePartitioner([100, 200])
        assert p.shard_for(100) == 1  # 100 >= 100, so shard 1
        assert p.shard_for(99) == 0

    def test_num_shards(self) -> None:
        p = RangePartitioner([100, 200, 300])
        assert p.num_shards == 4

    def test_single_split(self) -> None:
        p = RangePartitioner([500])
        assert p.shard_for(0) == 0
        assert p.shard_for(500) == 1
        assert p.shard_for(999) == 1


class TestRangePartitionRouting:
    def test_put_routes_to_correct_shard(self) -> None:
        store = ShardedStore(RangePartitioner([100, 200]))
        store.put(50, "order_50")
        store.put(150, "order_150")
        store.put(250, "order_250")

        assert store.shards[0].get(50) == "order_50"
        assert store.shards[1].get(150) == "order_150"
        assert store.shards[2].get(250) == "order_250"

    def test_get_from_correct_shard(self) -> None:
        store = ShardedStore(RangePartitioner([100, 200]))
        store.put(50, "A")
        store.put(150, "B")
        assert store.get(50) == "A"
        assert store.get(150) == "B"
        assert store.get(999) is None


# ── Hash Partitioning ──


class TestHashPartitioner:
    def test_distributes_to_valid_shards(self) -> None:
        p = HashPartitioner(4)
        for key in range(1000):
            sid = p.shard_for(key)
            assert 0 <= sid < 4

    def test_deterministic(self) -> None:
        p = HashPartitioner(4)
        results = [p.shard_for(42) for _ in range(100)]
        assert len(set(results)) == 1  # always same shard

    def test_distributes_evenly(self) -> None:
        """With enough keys, hash partitioning should be roughly even."""
        p = HashPartitioner(4)
        counts = [0] * 4
        for key in range(10_000):
            counts[p.shard_for(key)] += 1

        mean = 10_000 / 4
        for c in counts:
            # Each shard should be within 20% of the mean
            assert abs(c - mean) / mean < 0.20, f"count={c}, mean={mean}"

    def test_num_shards(self) -> None:
        p = HashPartitioner(8)
        assert p.num_shards == 8


class TestHashPartitionStore:
    def test_put_get_across_shards(self) -> None:
        store = ShardedStore(HashPartitioner(4))
        for i in range(100):
            store.put(i, f"val_{i}")

        for i in range(100):
            assert store.get(i) == f"val_{i}"

    def test_even_distribution(self) -> None:
        store = ShardedStore(HashPartitioner(4))
        for i in range(10_000):
            store.put(i, i)

        sizes = store.shard_sizes()
        mean = 10_000 / 4
        for s in sizes:
            assert abs(s - mean) / mean < 0.20


# ── Get / Put / Delete ──


class TestCRUDOperations:
    def test_put_and_get(self) -> None:
        store = ShardedStore(HashPartitioner(3))
        store.put(1, "one")
        store.put(2, "two")
        assert store.get(1) == "one"
        assert store.get(2) == "two"

    def test_get_missing_key(self) -> None:
        store = ShardedStore(HashPartitioner(3))
        assert store.get(999) is None

    def test_delete_existing(self) -> None:
        store = ShardedStore(HashPartitioner(3))
        store.put(1, "one")
        assert store.delete(1) is True
        assert store.get(1) is None

    def test_delete_missing(self) -> None:
        store = ShardedStore(HashPartitioner(3))
        assert store.delete(1) is False

    def test_overwrite(self) -> None:
        store = ShardedStore(HashPartitioner(3))
        store.put(1, "v1")
        store.put(1, "v2")
        assert store.get(1) == "v2"

    def test_total_keys(self) -> None:
        store = ShardedStore(HashPartitioner(4))
        for i in range(50):
            store.put(i, i)
        assert store.total_keys() == 50


# ── Hot Spot Detection ──


class TestHotSpotDetection:
    def test_ops_count_tracked(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        store.put(50, "a")   # shard 0
        store.put(150, "b")  # shard 1
        store.get(50)        # shard 0
        assert store.ops_count[0] == 2
        assert store.ops_count[1] == 1

    def test_hottest_shard(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        for i in range(10):
            store.put(i, i)  # all go to shard 0 (< 100)
        store.put(150, "x")  # shard 1
        sid, count = store.hottest_shard()
        assert sid == 0
        assert count == 10

    def test_load_imbalance_perfectly_balanced(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        store.put(50, "a")   # shard 0
        store.put(150, "b")  # shard 1
        assert store.load_imbalance() == 1.0

    def test_load_imbalance_skewed(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        for i in range(10):
            store.put(i, i)  # all shard 0
        # 10 ops on shard 0, 0 on shard 1 => mean = 5, max = 10
        assert store.load_imbalance() == 2.0

    def test_load_imbalance_no_ops(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        assert store.load_imbalance() == 0.0

    def test_reset_stats(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        store.put(50, "a")
        store.reset_stats()
        assert store.ops_count == [0, 0]


# ── Range Scan Across Shards ──


class TestRangeScan:
    def test_scan_across_range_partitions(self) -> None:
        store = ShardedStore(RangePartitioner([100, 200]))
        for i in [50, 90, 110, 150, 210, 250]:
            store.put(i, f"val_{i}")

        results = store.scan(80, 220)
        keys = [k for k, _ in results]
        assert keys == [90, 110, 150, 210]

    def test_scan_across_hash_partitions(self) -> None:
        store = ShardedStore(HashPartitioner(4))
        for i in range(100):
            store.put(i, i * 10)

        results = store.scan(20, 30)
        assert len(results) == 10
        assert results[0] == (20, 200)
        assert results[-1] == (29, 290)

    def test_scan_empty_range(self) -> None:
        store = ShardedStore(HashPartitioner(3))
        store.put(1, "a")
        store.put(100, "b")
        assert store.scan(50, 60) == []

    def test_scan_returns_sorted(self) -> None:
        store = ShardedStore(HashPartitioner(4))
        for i in [5, 3, 8, 1, 9, 2, 7]:
            store.put(i, i)
        results = store.scan(1, 10)
        keys = [k for k, _ in results]
        assert keys == sorted(keys)


# ── Reshard ──


class TestReshard:
    def test_reshard_preserves_all_data(self) -> None:
        store = ShardedStore(RangePartitioner([100, 200]))
        for i in range(300):
            store.put(i, f"val_{i}")

        moved = store.reshard(HashPartitioner(5))
        assert moved == 300

        # All data still accessible
        for i in range(300):
            assert store.get(i) == f"val_{i}"

    def test_reshard_changes_partitioner(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        store.put(50, "a")
        store.reshard(HashPartitioner(4))
        assert isinstance(store.partitioner, HashPartitioner)
        assert len(store.shards) == 4

    def test_reshard_resets_stats(self) -> None:
        store = ShardedStore(RangePartitioner([100]))
        store.put(50, "a")
        assert sum(store.ops_count) > 0
        store.reshard(HashPartitioner(3))
        assert sum(store.ops_count) == 0

    def test_reshard_from_hash_to_range(self) -> None:
        store = ShardedStore(HashPartitioner(4))
        for i in range(200):
            store.put(i, i * 2)

        store.reshard(RangePartitioner([50, 100, 150]))
        assert store.total_keys() == 200
        for i in range(200):
            assert store.get(i) == i * 2
