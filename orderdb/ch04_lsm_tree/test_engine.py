"""Tests for Chapter 04: LSM Tree."""

import os
import tempfile
import shutil

from orderdb.ch04_lsm_tree.engine import (
    Memtable, SSTable, LSMTree, merge_sstables, TOMBSTONE,
)


class TestMemtable:
    def test_put_and_get(self) -> None:
        mt = Memtable()
        mt.put(10, 100)
        mt.put(5, 50)
        mt.put(15, 150)

        assert mt.get(10) == 100
        assert mt.get(5) == 50
        assert mt.get(15) == 150
        assert mt.get(99) is None

    def test_update(self) -> None:
        mt = Memtable()
        mt.put(10, 100)
        mt.put(10, 200)
        assert mt.get(10) == 200

    def test_entries_sorted(self) -> None:
        mt = Memtable()
        mt.put(30, 3)
        mt.put(10, 1)
        mt.put(20, 2)

        entries = mt.entries()
        assert entries == [(10, 1), (20, 2), (30, 3)]

    def test_range_scan(self) -> None:
        mt = Memtable()
        for i in range(100):
            mt.put(i, i * 10)

        results = mt.range_scan(20, 30)
        assert len(results) == 11
        assert results[0] == (20, 200)

    def test_delete(self) -> None:
        mt = Memtable()
        mt.put(10, 100)
        mt.delete(10)
        assert mt.get(10) == TOMBSTONE

    def test_is_full(self) -> None:
        mt = Memtable(max_size=5)
        for i in range(5):
            mt.put(i, i)
        assert mt.is_full


class TestSSTable:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()

    def teardown_method(self) -> None:
        shutil.rmtree(self.tmpdir)

    def test_write_and_read(self) -> None:
        entries = [(i, i * 10) for i in range(100)]
        path = os.path.join(self.tmpdir, "test.sst")

        sst = SSTable.write(path, entries)
        sst2 = SSTable(path)
        sst2.open()

        assert sst2.get(50) == 500
        assert sst2.get(0) == 0
        assert sst2.get(99) == 990
        assert sst2.get(100) is None

    def test_range_scan(self) -> None:
        entries = [(i, i * 10) for i in range(1000)]
        path = os.path.join(self.tmpdir, "test.sst")
        SSTable.write(path, entries)

        sst = SSTable(path)
        sst.open()

        results = sst.range_scan(100, 110)
        assert len(results) == 11
        assert results[0] == (100, 1000)

    def test_large_sstable(self) -> None:
        entries = [(i, i) for i in range(10_000)]
        path = os.path.join(self.tmpdir, "large.sst")
        SSTable.write(path, entries)

        sst = SSTable(path)
        sst.open()

        assert sst.get(0) == 0
        assert sst.get(5000) == 5000
        assert sst.get(9999) == 9999
        assert sst.num_entries == 10_000


class TestMerge:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()

    def teardown_method(self) -> None:
        shutil.rmtree(self.tmpdir)

    def test_merge_two(self) -> None:
        sst1 = SSTable.write(
            os.path.join(self.tmpdir, "a.sst"),
            [(1, 10), (3, 30), (5, 50)],
        )
        sst1.open()

        sst2 = SSTable.write(
            os.path.join(self.tmpdir, "b.sst"),
            [(2, 20), (4, 40), (6, 60)],
        )
        sst2.open()

        merged = merge_sstables(
            [sst1, sst2],
            os.path.join(self.tmpdir, "merged.sst"),
        )
        merged.open()

        assert merged.num_entries == 6
        for i in range(1, 7):
            assert merged.get(i) == i * 10

    def test_merge_overlapping_keys(self) -> None:
        """First input (newer) wins for duplicate keys."""
        sst1 = SSTable.write(
            os.path.join(self.tmpdir, "newer.sst"),
            [(1, 999), (3, 30)],
        )
        sst1.open()

        sst2 = SSTable.write(
            os.path.join(self.tmpdir, "older.sst"),
            [(1, 10), (2, 20)],
        )
        sst2.open()

        merged = merge_sstables(
            [sst1, sst2],
            os.path.join(self.tmpdir, "merged.sst"),
        )
        merged.open()

        assert merged.get(1) == 999  # newer wins
        assert merged.get(2) == 20
        assert merged.get(3) == 30


class TestLSMTree:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()

    def teardown_method(self) -> None:
        shutil.rmtree(self.tmpdir)

    def test_basic_put_get(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=100)
        lsm.put(1, 10)
        lsm.put(2, 20)

        assert lsm.get(1) == 10
        assert lsm.get(2) == 20
        assert lsm.get(3) is None

    def test_flush_to_sstable(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=10)

        for i in range(20):
            lsm.put(i, i * 10)

        assert lsm.stats["num_sstables"] >= 1

        # All data should be readable
        for i in range(20):
            assert lsm.get(i) == i * 10

    def test_delete(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=100)
        lsm.put(1, 10)
        lsm.delete(1)

        assert lsm.get(1) is None

    def test_delete_across_flush(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=5)

        lsm.put(1, 10)
        lsm.put(2, 20)
        lsm.put(3, 30)
        lsm.put(4, 40)
        # Force flush
        lsm.flush()

        # Delete from previous SSTable
        lsm.delete(2)

        assert lsm.get(2) is None
        assert lsm.get(1) == 10

    def test_compact(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=10)

        for i in range(50):
            lsm.put(i, i * 10)
        lsm.flush()

        assert lsm.stats["num_sstables"] >= 2

        lsm.compact()
        assert lsm.stats["num_sstables"] == 1

        for i in range(50):
            assert lsm.get(i) == i * 10

    def test_range_scan(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=20)

        for i in range(100):
            lsm.put(i, i * 10)
        lsm.flush()

        results = lsm.range_scan(40, 60)
        assert len(results) == 21
        assert results[0] == (40, 400)
        assert results[-1] == (60, 600)

    def test_newer_value_wins(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=5)

        lsm.put(1, 100)
        lsm.flush()
        lsm.put(1, 200)  # newer

        assert lsm.get(1) == 200

    def test_reopen(self) -> None:
        lsm = LSMTree(self.tmpdir, memtable_size=10)
        for i in range(30):
            lsm.put(i, i * 10)
        lsm.flush()

        # Reopen
        lsm2 = LSMTree(self.tmpdir, memtable_size=10)
        lsm2.open()

        for i in range(30):
            assert lsm2.get(i) == i * 10
