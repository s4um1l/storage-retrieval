"""Tests for Chapter 01: FlatFileStore."""

import os
import tempfile

from orderdb.shared.order import Order, OrderStatus
from orderdb.shared.generators import generate_orders
from orderdb.ch01_flat_file.engine import FlatFileStore


def make_order(order_id: int, **kwargs) -> Order:
    defaults = dict(
        customer_id=1,
        restaurant_id=1,
        timestamp=1700000000.0,
        total_cents=1500,
        status=OrderStatus.PLACED,
        item_count=3,
        delivery_zone=1,
    )
    defaults.update(kwargs)
    return Order(order_id=order_id, **defaults)


class TestFlatFileStore:
    def setup_method(self) -> None:
        self.tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".dat")
        self.tmp.close()
        self.path = self.tmp.name

    def teardown_method(self) -> None:
        os.unlink(self.path)

    def test_append_and_count(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        assert store.count == 0
        store.append(make_order(1))
        assert store.count == 1
        store.append(make_order(2))
        assert store.count == 2

        store.close()

    def test_append_returns_offset(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        off0 = store.append(make_order(1))
        off1 = store.append(make_order(2))

        assert off0 == 0
        assert off1 == 33  # ORDER_SIZE

        store.close()

    def test_read_at(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        order = make_order(42, restaurant_id=7, total_cents=2500)
        offset = store.append(order)

        result = store.read_at(offset)
        assert result.order_id == 42
        assert result.restaurant_id == 7
        assert result.total_cents == 2500

        store.close()

    def test_scan_all(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        for i in range(100):
            store.append(make_order(i + 1))

        orders = list(store.scan_all())
        assert len(orders) == 100
        assert orders[0].order_id == 1
        assert orders[99].order_id == 100

        store.close()

    def test_find_by_id_found(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        for i in range(50):
            store.append(make_order(i + 1, restaurant_id=i % 5))

        result = store.find_by_id(25)
        assert result is not None
        assert result.order_id == 25

        store.close()

    def test_find_by_id_not_found(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        store.append(make_order(1))
        store.append(make_order(2))

        result = store.find_by_id(999)
        assert result is None

        store.close()

    def test_find_by_restaurant(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        for i in range(100):
            store.append(make_order(i + 1, restaurant_id=i % 5))

        results = store.find_by_restaurant(3)
        assert len(results) == 20
        assert all(o.restaurant_id == 3 for o in results)

        store.close()

    def test_count_by_status(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        for i in range(6):
            store.append(make_order(i + 1, status=OrderStatus(i)))
        store.append(make_order(7, status=OrderStatus.DELIVERED))

        counts = store.count_by_status()
        assert counts["DELIVERED"] == 2
        assert counts["PLACED"] == 1

        store.close()

    def test_find_in_time_range(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        base = 1700000000.0
        for i in range(10):
            store.append(make_order(i + 1, timestamp=base + i * 3600))

        # Orders from hour 3 to hour 6
        results = store.find_in_time_range(base + 3 * 3600, base + 6 * 3600)
        assert len(results) == 4  # orders 4, 5, 6, 7 (hours 3,4,5,6)

        store.close()

    def test_large_scan_buffering(self) -> None:
        """Ensure page-buffered scan works across page boundaries."""
        store = FlatFileStore(self.path)
        store.open(create=True)

        # 500 orders spans multiple pages (500 * 33 = 16500 bytes = ~4 pages)
        orders = generate_orders(500)
        for o in orders:
            store.append(o)

        scanned = list(store.scan_all())
        assert len(scanned) == 500
        assert scanned[0].order_id == orders[0].order_id
        assert scanned[499].order_id == orders[499].order_id

        store.close()

    def test_empty_store(self) -> None:
        store = FlatFileStore(self.path)
        store.open(create=True)

        assert store.count == 0
        assert list(store.scan_all()) == []
        assert store.find_by_id(1) is None

        store.close()
