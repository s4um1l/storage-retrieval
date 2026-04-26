"""Tests for Chapter 02: HashIndexedStore."""

import os
import tempfile

from orderdb.shared.order import Order, OrderStatus
from orderdb.shared.generators import generate_orders
from orderdb.ch02_hash_index.engine import HashIndexedStore


def make_order(order_id: int, **kwargs) -> Order:
    defaults = dict(
        customer_id=1, restaurant_id=1, timestamp=1700000000.0,
        total_cents=1500, status=OrderStatus.PLACED, item_count=3, delivery_zone=1,
    )
    defaults.update(kwargs)
    return Order(order_id=order_id, **defaults)


class TestHashIndexedStore:
    def setup_method(self) -> None:
        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, "test.dat")

    def teardown_method(self) -> None:
        import shutil
        shutil.rmtree(self.tmpdir)

    def test_put_and_get(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        store.put(make_order(1, total_cents=999))
        store.put(make_order(2, total_cents=1500))

        r1 = store.get(1)
        r2 = store.get(2)
        assert r1 is not None and r1.total_cents == 999
        assert r2 is not None and r2.total_cents == 1500

        store.close()

    def test_get_nonexistent(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        store.put(make_order(1))
        assert store.get(999) is None

        store.close()

    def test_contains(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        store.put(make_order(42))
        assert store.contains(42)
        assert not store.contains(43)

        store.close()

    def test_count(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        assert store.count == 0
        store.put(make_order(1))
        store.put(make_order(2))
        assert store.count == 2

        store.close()

    def test_hint_file_save_and_load(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        for i in range(100):
            store.put(make_order(i + 1, total_cents=i * 100))
        store.save_hint_file()
        store.close()

        # Reopen — should load from hint file
        store2 = HashIndexedStore(self.path)
        store2.open()

        assert store2.count == 100
        r = store2.get(50)
        assert r is not None and r.total_cents == 4900

        store2.close()

    def test_rebuild_index_without_hint(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        for i in range(100):
            store.put(make_order(i + 1, restaurant_id=i % 5))
        store.close()

        # Reopen without hint file — must rebuild from data
        store2 = HashIndexedStore(self.path)
        store2.open()

        assert store2.count == 100
        r = store2.get(75)
        assert r is not None and r.restaurant_id == 4

        store2.close()

    def test_scan_all(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        for i in range(50):
            store.put(make_order(i + 1))

        orders = list(store.scan_all())
        assert len(orders) == 50

        store.close()

    def test_update_order(self) -> None:
        """Appending a new version of an order updates the index."""
        store = HashIndexedStore(self.path)
        store.open(create=True)

        store.put(make_order(1, total_cents=1000))
        store.put(make_order(1, total_cents=2000))  # overwrite

        r = store.get(1)
        assert r is not None and r.total_cents == 2000
        # Note: old version still on disk (append-only), but index points to new one

        store.close()

    def test_large_dataset(self) -> None:
        store = HashIndexedStore(self.path)
        store.open(create=True)

        orders = generate_orders(1000)
        for o in orders:
            store.put(o)

        assert store.count == 1000
        # Spot check
        r = store.get(500)
        assert r is not None and r.order_id == 500

        store.close()
