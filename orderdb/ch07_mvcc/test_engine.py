"""Tests for Chapter 07: MVCC Store with snapshot isolation."""

from orderdb.ch07_mvcc.engine import MVCCStore


class TestBasicPutGet:
    def test_put_and_get(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "order:1", 100)
        assert store.get(t1, "order:1") == 100

    def test_get_missing_key(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        assert store.get(t1, "nonexistent") is None

    def test_overwrite_value(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "v1")
        t2 = store.begin_txn()
        store.put(t2, "k", "v2")
        # Both txns see their respective versions
        assert store.get(t1, "k") == "v1"
        assert store.get(t2, "k") == "v2"


class TestSnapshotIsolation:
    def test_writer_does_not_affect_earlier_reader(self) -> None:
        """Core MVCC property: a write at t2 is invisible to t1."""
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "price", 50)

        t2 = store.begin_txn()  # reader starts before writer
        t3 = store.begin_txn()
        store.put(t3, "price", 99)  # writer updates price

        # t2 still sees the old price — snapshot isolation
        assert store.get(t2, "price") == 50
        # t3 sees its own write
        assert store.get(t3, "price") == 99

    def test_later_reader_sees_committed_write(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "x", 10)

        t2 = store.begin_txn()
        store.put(t2, "x", 20)

        t3 = store.begin_txn()
        # t3 (started after t2) sees t2's write
        assert store.get(t3, "x") == 20

    def test_concurrent_readers_different_snapshots(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "balance", 1000)

        t2 = store.begin_txn()  # snapshot at this point

        t3 = store.begin_txn()
        store.put(t3, "balance", 500)  # debit

        t4 = store.begin_txn()  # snapshot after debit

        assert store.get(t2, "balance") == 1000  # old snapshot
        assert store.get(t4, "balance") == 500   # new snapshot


class TestMultipleVersions:
    def test_version_chain_grows(self) -> None:
        store = MVCCStore()
        for i in range(5):
            t = store.begin_txn()
            store.put(t, "k", f"v{i}")

        assert store.version_count("k") == 5

    def test_each_txn_sees_correct_version(self) -> None:
        store = MVCCStore()
        txns = []
        for i in range(5):
            t = store.begin_txn()
            store.put(t, "k", f"v{i}")
            txns.append(t)

        # Each txn sees its own write
        for i, t in enumerate(txns):
            assert store.get(t, "k") == f"v{i}"

    def test_reader_between_writes(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "first")

        t_reader = store.begin_txn()  # between writes

        t3 = store.begin_txn()
        store.put(t3, "k", "second")

        assert store.get(t_reader, "k") == "first"


class TestDelete:
    def test_delete_makes_key_invisible(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "val")

        t2 = store.begin_txn()
        store.delete(t2, "k")

        assert store.get(t2, "k") is None

    def test_delete_is_a_tombstone_version(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "val")

        t2 = store.begin_txn()
        store.delete(t2, "k")

        # The version chain has 2 entries (put + tombstone)
        assert store.version_count("k") == 2

    def test_delete_does_not_affect_earlier_snapshot(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "val")

        t_reader = store.begin_txn()  # snapshot before delete

        t3 = store.begin_txn()
        store.delete(t3, "k")

        # Old snapshot still sees the value
        assert store.get(t_reader, "k") == "val"
        # New snapshot sees deletion
        assert store.get(t3, "k") is None

    def test_put_after_delete(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "v1")

        t2 = store.begin_txn()
        store.delete(t2, "k")

        t3 = store.begin_txn()
        store.put(t3, "k", "v2")

        assert store.get(t1, "k") == "v1"
        assert store.get(t2, "k") is None
        assert store.get(t3, "k") == "v2"


class TestGarbageCollection:
    def test_gc_removes_old_versions(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "v1")
        t2 = store.begin_txn()
        store.put(t2, "k", "v2")
        t3 = store.begin_txn()
        store.put(t3, "k", "v3")

        assert store.version_count("k") == 3

        # GC with oldest_active = t3: only t3 needs to be visible,
        # but keep one base version below t3
        pruned = store.gc(t3)
        assert pruned == 1  # v1 removed, v2 kept as base, v3 kept
        assert store.version_count("k") == 2

    def test_gc_keeps_base_version(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "v1")
        t2 = store.begin_txn()
        store.put(t2, "k", "v2")

        # oldest_active = t2: need v2 (>= t2) and v1 as base (< t2)
        pruned = store.gc(t2)
        assert pruned == 0
        assert store.version_count("k") == 2

    def test_gc_no_active_txns(self) -> None:
        """If oldest_active is beyond all versions, keep only the latest."""
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "k", "v1")
        t2 = store.begin_txn()
        store.put(t2, "k", "v2")
        t3 = store.begin_txn()
        store.put(t3, "k", "v3")

        # oldest_active = t3 + 10: all versions are below threshold
        pruned = store.gc(t3 + 10)
        # Keeps only v3 as the base
        assert pruned == 2
        assert store.version_count("k") == 1
        # Latest txn can still read v3
        assert store.get(t3 + 10, "k") == "v3"

    def test_gc_multiple_keys(self) -> None:
        store = MVCCStore()
        for i in range(5):
            t = store.begin_txn()
            store.put(t, "a", f"a{i}")
            store.put(t, "b", f"b{i}")

        assert store.total_versions() == 10

        # GC with oldest = latest txn (5): prune old versions
        pruned = store.gc(5)
        assert pruned > 0
        assert store.total_versions() < 10


class TestScan:
    def test_basic_range_scan(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "a", 1)
        store.put(t1, "b", 2)
        store.put(t1, "c", 3)
        store.put(t1, "d", 4)

        results = store.scan(t1, "b", "d")
        assert results == [("b", 2), ("c", 3)]

    def test_scan_respects_snapshot(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "a", 1)
        store.put(t1, "b", 2)

        t_reader = store.begin_txn()

        t3 = store.begin_txn()
        store.put(t3, "a", 100)
        store.put(t3, "c", 3)  # new key

        # Reader snapshot doesn't see t3's changes
        results = store.scan(t_reader, "a", "z")
        assert results == [("a", 1), ("b", 2)]

        # t3 sees everything
        results = store.scan(t3, "a", "z")
        assert results == [("a", 100), ("b", 2), ("c", 3)]

    def test_scan_excludes_deleted_keys(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "a", 1)
        store.put(t1, "b", 2)
        store.put(t1, "c", 3)

        t2 = store.begin_txn()
        store.delete(t2, "b")

        results = store.scan(t2, "a", "z")
        assert results == [("a", 1), ("c", 3)]

    def test_scan_empty_range(self) -> None:
        store = MVCCStore()
        t1 = store.begin_txn()
        store.put(t1, "a", 1)

        results = store.scan(t1, "m", "z")
        assert results == []
