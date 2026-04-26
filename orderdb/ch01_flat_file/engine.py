"""Flat File Storage: the simplest possible storage engine.

Append orders to a file. To find an order, scan the entire file.
This is O(1) writes and O(N) reads — the baseline that every
subsequent chapter improves upon.

Key design choices:
- Fixed-size records (ORDER_SIZE bytes each) for direct offset math
- Page-buffered reads (read PAGE_SIZE bytes at a time, not one record)
- No index, no metadata — just raw serialized orders back-to-back
"""

import os
from pathlib import Path
from collections.abc import Iterator

from orderdb.shared.order import Order
from orderdb.shared.serialization import (
    serialize_order,
    deserialize_order,
    ORDER_SIZE,
)
from orderdb.ch00_foundations.engine import PAGE_SIZE


class FlatFileStore:
    """Append-only flat file of serialized Order records.

    Write path:  serialize order → append to end of file → done
    Read path:   read file page-by-page → deserialize each record → check predicate

    This is what a database would look like if you never heard of indexes.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._fd: int | None = None

    def open(self, create: bool = False) -> None:
        flags = os.O_RDWR
        if create:
            flags |= os.O_CREAT | os.O_TRUNC
        self._fd = os.open(str(self.path), flags, 0o644)

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "FlatFileStore":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @property
    def count(self) -> int:
        """Number of records in the file."""
        size = os.fstat(self._fd).st_size  # type: ignore[arg-type]
        return size // ORDER_SIZE

    def append(self, order: Order) -> int:
        """Append an order to the end of the file. Returns the file offset.

        This is the only write operation. O(1) — just a sequential write
        to the end of the file. This is as fast as writes get.
        """
        data = serialize_order(order)
        offset = os.lseek(self._fd, 0, os.SEEK_END)  # type: ignore[arg-type]
        os.write(self._fd, data)  # type: ignore[arg-type]
        return offset

    def read_at(self, offset: int) -> Order:
        """Read a single order at a known file offset.

        O(1) if you already know the offset. But how do you know
        the offset without an index? That's the whole problem.
        """
        data = os.pread(self._fd, ORDER_SIZE, offset)  # type: ignore[arg-type]
        return deserialize_order(data)

    def scan_all(self) -> Iterator[Order]:
        """Read every order in the file, page-buffered.

        Instead of reading ORDER_SIZE bytes at a time (33 bytes = 33 syscalls
        per 33 bytes of data), we read PAGE_SIZE bytes at a time (4096 bytes =
        1 syscall per ~124 orders). This is the difference between a naive
        scan and a buffered scan.

        Still O(N) — we read every record. But the constant factor matters:
        buffered reads are 50-100x faster than byte-at-a-time reads.
        """
        offset = 0
        file_size = os.fstat(self._fd).st_size  # type: ignore[arg-type]

        while offset < file_size:
            # Read a full page (may contain multiple records)
            chunk = os.pread(self._fd, PAGE_SIZE, offset)  # type: ignore[arg-type]
            if not chunk:
                break

            # Extract complete records from this chunk
            pos = 0
            while pos + ORDER_SIZE <= len(chunk):
                yield deserialize_order(chunk[pos : pos + ORDER_SIZE])
                pos += ORDER_SIZE

            offset += pos  # advance by actual bytes consumed (not PAGE_SIZE)

    def find_by_id(self, order_id: int) -> Order | None:
        """Find an order by its ID. Scans the entire file.

        O(N) — the fundamental limitation of flat files.
        On average, scans half the file. Worst case, the entire file.
        """
        for order in self.scan_all():
            if order.order_id == order_id:
                return order
        return None

    def find_by_restaurant(self, restaurant_id: int) -> list[Order]:
        """Find all orders for a restaurant. Must scan everything.

        Unlike find_by_id, this can't stop early — there could be
        matching orders anywhere in the file.
        """
        return [o for o in self.scan_all() if o.restaurant_id == restaurant_id]

    def count_by_status(self) -> dict[str, int]:
        """Count orders by status. Full scan aggregation."""
        counts: dict[str, int] = {}
        for order in self.scan_all():
            name = order.status.name
            counts[name] = counts.get(name, 0) + 1
        return counts

    def find_in_time_range(self, start_ts: float, end_ts: float) -> list[Order]:
        """Find all orders in a time range. Full scan — O(N).

        This is the query that will motivate B-trees in Chapter 03:
        "show me all orders from the lunch rush" shouldn't require
        reading every order ever placed.
        """
        return [
            o for o in self.scan_all()
            if start_ts <= o.timestamp <= end_ts
        ]

    def sync(self) -> None:
        """Force data to disk."""
        os.fsync(self._fd)  # type: ignore[arg-type]
