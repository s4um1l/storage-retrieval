"""Hash-Indexed Storage: O(1) point lookups via in-memory hash map.

Wraps the FlatFileStore from Chapter 01. Maintains a Python dict
mapping order_id → file offset. One hash lookup + one disk read
to find any order.

This is essentially the Bitcask storage model (used by Riak):
- All keys (and their file offsets) live in memory
- Values live on disk in an append-only log
- Reads: hash lookup → seek to offset → read value
- Writes: append to log → update hash map

Limitations that motivate Chapter 03:
1. No range queries — hash maps don't support "all orders from 2pm-3pm"
2. All keys must fit in RAM — 1M orders × 16 bytes/entry = 16MB (ok),
   but 1B orders × 16 bytes = 16GB (not ok)
3. Crash loses the index — must rebuild by scanning the entire file
"""

import os
import struct
from pathlib import Path
from collections.abc import Iterator

from orderdb.shared.order import Order
from orderdb.shared.serialization import (
    serialize_order,
    deserialize_order,
    ORDER_SIZE,
)


# Hint file format: each entry is (order_id: uint64, offset: uint64) = 16 bytes
HINT_ENTRY_FORMAT = ">QQ"
HINT_ENTRY_SIZE = struct.calcsize(HINT_ENTRY_FORMAT)


class HashIndexedStore:
    """Append-only file with an in-memory hash index.

    The data file is identical to FlatFileStore — just serialized orders
    back-to-back. The magic is the index: a Python dict that maps
    order_id → byte offset in the data file.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.hint_path = self.path.with_suffix(".hint")
        self._fd: int | None = None
        self._index: dict[int, int] = {}  # order_id → file offset

    def open(self, create: bool = False) -> None:
        flags = os.O_RDWR
        if create:
            flags |= os.O_CREAT | os.O_TRUNC
            self._index.clear()
        self._fd = os.open(str(self.path), flags, 0o644)

        if not create:
            # Try loading hint file first (fast), fall back to full scan
            if self.hint_path.exists():
                self._load_hint_file()
            else:
                self._rebuild_index()

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "HashIndexedStore":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @property
    def count(self) -> int:
        return len(self._index)

    @property
    def index_memory_bytes(self) -> int:
        """Approximate memory used by the index.

        Python dict overhead: ~64 bytes per entry (key + value + dict overhead).
        This is much more than the theoretical 16 bytes (two 8-byte ints)
        because Python objects have headers, and dicts use open addressing
        with ~33% slack space.
        """
        import sys
        return sys.getsizeof(self._index) + sum(
            sys.getsizeof(k) + sys.getsizeof(v)
            for k, v in self._index.items()
        )

    def put(self, order: Order) -> int:
        """Append an order and update the index. Returns file offset."""
        data = serialize_order(order)
        offset = os.lseek(self._fd, 0, os.SEEK_END)  # type: ignore[arg-type]
        os.write(self._fd, data)  # type: ignore[arg-type]
        self._index[order.order_id] = offset
        return offset

    def get(self, order_id: int) -> Order | None:
        """O(1) lookup: hash map → file offset → read record.

        This is the whole point. Instead of scanning N records,
        we do one dict lookup and one disk read.
        """
        offset = self._index.get(order_id)
        if offset is None:
            return None
        data = os.pread(self._fd, ORDER_SIZE, offset)  # type: ignore[arg-type]
        return deserialize_order(data)

    def contains(self, order_id: int) -> bool:
        """Check if an order exists without reading from disk."""
        return order_id in self._index

    def scan_all(self) -> Iterator[Order]:
        """Full scan — same as FlatFileStore. Hash index doesn't help here."""
        file_size = os.fstat(self._fd).st_size  # type: ignore[arg-type]
        offset = 0
        while offset + ORDER_SIZE <= file_size:
            data = os.pread(self._fd, ORDER_SIZE, offset)  # type: ignore[arg-type]
            yield deserialize_order(data)
            offset += ORDER_SIZE

    def _rebuild_index(self) -> None:
        """Reconstruct the hash index by scanning the entire data file.

        This is what happens on startup if there's no hint file.
        At 1M orders, this takes seconds. At 100M, minutes.
        That's why hint files exist.
        """
        self._index.clear()
        for order in self.scan_all():
            offset = (order.order_id - 1) * ORDER_SIZE  # derive from scan position
        # Actually, let's scan properly with offsets
        self._index.clear()
        file_size = os.fstat(self._fd).st_size  # type: ignore[arg-type]
        offset = 0
        while offset + ORDER_SIZE <= file_size:
            data = os.pread(self._fd, ORDER_SIZE, offset)  # type: ignore[arg-type]
            order = deserialize_order(data)
            self._index[order.order_id] = offset
            offset += ORDER_SIZE

    def save_hint_file(self) -> None:
        """Write the index to a hint file for fast restart.

        Format: packed (order_id, offset) pairs. No framing needed
        because entries are fixed-size.

        Hint file size: N × 16 bytes. For 1M orders: 16MB.
        Loading this is much faster than re-scanning the data file
        because it's smaller and has no deserialization overhead.
        """
        with open(self.hint_path, "wb") as f:
            for order_id, offset in self._index.items():
                f.write(struct.pack(HINT_ENTRY_FORMAT, order_id, offset))

    def _load_hint_file(self) -> None:
        """Load the index from a hint file."""
        self._index.clear()
        with open(self.hint_path, "rb") as f:
            while True:
                data = f.read(HINT_ENTRY_SIZE)
                if len(data) < HINT_ENTRY_SIZE:
                    break
                order_id, offset = struct.unpack(HINT_ENTRY_FORMAT, data)
                self._index[order_id] = offset

    def sync(self) -> None:
        os.fsync(self._fd)  # type: ignore[arg-type]
