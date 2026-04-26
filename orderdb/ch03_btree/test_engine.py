"""Tests for Chapter 03: B-Tree."""

import os
import tempfile
import random

from orderdb.ch03_btree.engine import (
    BTree, BTreeNode, MAX_LEAF_KEYS, MAX_INTERNAL_KEYS,
    NODE_TYPE_LEAF, NODE_TYPE_INTERNAL,
)


class TestBTreeNode:
    def test_leaf_serialize_roundtrip(self) -> None:
        node = BTreeNode(1, NODE_TYPE_LEAF)
        node.keys = [10, 20, 30]
        node.values = [100, 200, 300]
        node.next_leaf = 5

        data = node.serialize()
        node2 = BTreeNode.deserialize(1, data)

        assert node2.is_leaf
        assert node2.keys == [10, 20, 30]
        assert node2.values == [100, 200, 300]
        assert node2.next_leaf == 5

    def test_internal_serialize_roundtrip(self) -> None:
        node = BTreeNode(2, NODE_TYPE_INTERNAL)
        node.keys = [50, 100]
        node.children = [10, 20, 30]

        data = node.serialize()
        node2 = BTreeNode.deserialize(2, data)

        assert not node2.is_leaf
        assert node2.keys == [50, 100]
        assert node2.children == [10, 20, 30]

    def test_max_capacities(self) -> None:
        assert MAX_LEAF_KEYS > 100, f"Leaf capacity too low: {MAX_LEAF_KEYS}"
        assert MAX_INTERNAL_KEYS > 100, f"Internal capacity too low: {MAX_INTERNAL_KEYS}"


class TestBTree:
    def setup_method(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".btree")
        self.tmp.close()
        self.path = self.tmp.name

    def teardown_method(self) -> None:
        os.unlink(self.path)

    def test_insert_and_search(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        bt.insert(42, 1000)
        bt.insert(10, 2000)
        bt.insert(99, 3000)

        assert bt.search(42) == 1000
        assert bt.search(10) == 2000
        assert bt.search(99) == 3000
        assert bt.search(50) is None

        bt.close()

    def test_sequential_inserts(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        for i in range(1000):
            bt.insert(i, i * 100)

        for i in range(1000):
            assert bt.search(i) == i * 100

        assert bt.search(1001) is None
        bt.close()

    def test_reverse_inserts(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        for i in range(999, -1, -1):
            bt.insert(i, i * 100)

        for i in range(1000):
            assert bt.search(i) == i * 100

        bt.close()

    def test_random_inserts(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        keys = list(range(2000))
        random.Random(42).shuffle(keys)

        for k in keys:
            bt.insert(k, k * 10)

        for k in keys:
            assert bt.search(k) == k * 10

        bt.close()

    def test_range_scan(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        for i in range(100):
            bt.insert(i, i * 10)

        results = bt.range_scan(20, 30)
        assert len(results) == 11  # 20 through 30 inclusive
        assert results[0] == (20, 200)
        assert results[-1] == (30, 300)

        bt.close()

    def test_range_scan_empty(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        for i in range(100):
            bt.insert(i, i * 10)

        results = bt.range_scan(200, 300)
        assert len(results) == 0

        bt.close()

    def test_range_scan_full(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        for i in range(100):
            bt.insert(i, i * 10)

        results = bt.range_scan(0, 99)
        assert len(results) == 100

        bt.close()

    def test_height_grows(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        h1 = bt.height()
        assert h1 == 1  # just root leaf

        for i in range(1000):
            bt.insert(i, i)

        h2 = bt.height()
        assert h2 > 1  # should have split at least once

        bt.close()

    def test_count(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        for i in range(500):
            bt.insert(i, i)

        assert bt.count() == 500
        bt.close()

    def test_update_existing_key(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        bt.insert(42, 1000)
        bt.insert(42, 2000)

        assert bt.search(42) == 2000
        bt.close()

    def test_persistence(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        for i in range(500):
            bt.insert(i, i * 10)
        bt.sync()
        bt.close()

        bt2 = BTree(self.path)
        bt2.open()

        for i in range(500):
            assert bt2.search(i) == i * 10

        bt2.close()

    def test_large_dataset(self) -> None:
        bt = BTree(self.path)
        bt.open(create=True)

        n = 10_000
        keys = list(range(n))
        random.Random(123).shuffle(keys)

        for k in keys:
            bt.insert(k, k)

        # Spot checks
        for k in random.Random(456).sample(range(n), 100):
            assert bt.search(k) == k

        # Range scan
        results = bt.range_scan(5000, 5099)
        assert len(results) == 100

        bt.close()
