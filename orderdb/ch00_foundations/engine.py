"""Foundations: paged file I/O and memory hierarchy demonstrations.

This chapter has no "engine" in the traditional sense — it builds the
mental model for everything that follows. The key abstractions:

1. PagedFile: reads and writes fixed-size pages (4096 bytes = one OS page)
2. Sequential vs random I/O measurement
3. Memory hierarchy latency demonstration
"""

import os
import time
import tempfile
import struct
from pathlib import Path

PAGE_SIZE = 4096  # bytes — matches OS page size and typical SSD block


class PagedFile:
    """A file abstraction that reads and writes in fixed-size pages.

    Every storage engine in this project ultimately sits on top of paged I/O.
    This class makes the page boundary explicit rather than relying on
    OS buffering to hide it.
    """

    def __init__(self, path: str | Path, page_size: int = PAGE_SIZE):
        self.path = Path(path)
        self.page_size = page_size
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

    def __enter__(self) -> "PagedFile":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @property
    def num_pages(self) -> int:
        """How many full pages are in the file."""
        size = os.fstat(self._fd).st_size  # type: ignore[arg-type]
        return size // self.page_size

    def read_page(self, page_num: int) -> bytes:
        """Read a single page by its page number.

        This is the fundamental read operation. Every index lookup,
        every scan step, every node traversal eventually calls this.
        """
        offset = page_num * self.page_size
        data = os.pread(self._fd, self.page_size, offset)  # type: ignore[arg-type]
        if len(data) < self.page_size:
            # Pad short reads (last page may be partial)
            data = data + b"\x00" * (self.page_size - len(data))
        return data

    def write_page(self, page_num: int, data: bytes) -> None:
        """Write a single page by its page number.

        The data must be exactly page_size bytes. This discipline
        prevents accidentally writing partial pages, which would
        corrupt the on-disk structure.
        """
        assert len(data) == self.page_size, (
            f"Page data must be exactly {self.page_size} bytes, got {len(data)}"
        )
        offset = page_num * self.page_size
        os.pwrite(self._fd, data, offset)  # type: ignore[arg-type]

    def append_page(self, data: bytes) -> int:
        """Append a page and return its page number."""
        assert len(data) == self.page_size
        page_num = self.num_pages
        self.write_page(page_num, data)
        return page_num

    def sync(self) -> None:
        """Force data to disk. Without this, data may sit in OS cache."""
        os.fsync(self._fd)  # type: ignore[arg-type]


def measure_sequential_vs_random_io(
    num_pages: int = 1000,
) -> tuple[float, float]:
    """Write pages then measure sequential vs random read throughput.

    Returns (sequential_mb_per_sec, random_mb_per_sec).

    This is the single most important demonstration in this chapter:
    sequential I/O is 10-100x faster than random I/O on both SSDs and HDDs.
    """
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp_path = tmp.name

    try:
        pf = PagedFile(tmp_path)
        pf.open(create=True)

        # Write pages with identifiable content
        for i in range(num_pages):
            page = struct.pack(">I", i) + b"\x00" * (PAGE_SIZE - 4)
            pf.write_page(i, page)
        pf.sync()

        # Sequential read: pages 0, 1, 2, ..., N-1
        start = time.perf_counter()
        for i in range(num_pages):
            pf.read_page(i)
        sequential_time = time.perf_counter() - start

        # Random read: pages in shuffled order
        import random
        order = list(range(num_pages))
        random.Random(42).shuffle(order)

        start = time.perf_counter()
        for i in order:
            pf.read_page(i)
        random_time = time.perf_counter() - start

        pf.close()

        total_bytes = num_pages * PAGE_SIZE
        seq_mbps = (total_bytes / sequential_time) / (1024 * 1024) if sequential_time > 0 else 0
        rand_mbps = (total_bytes / random_time) / (1024 * 1024) if random_time > 0 else 0

        return seq_mbps, rand_mbps
    finally:
        os.unlink(tmp_path)


def measure_access_patterns() -> dict[str, float]:
    """Measure access latency for different data structures.

    Shows why data layout matters: iterating a list (contiguous memory)
    is faster than chasing pointers in a dict (scattered memory).
    """
    n = 1_000_000

    # Array-like access (contiguous memory)
    data = list(range(n))
    start = time.perf_counter()
    total = 0
    for x in data:
        total += x
    list_time = time.perf_counter() - start

    # Dict access (hash table, pointer chasing)
    d = {i: i for i in range(n)}
    keys = list(range(n))
    start = time.perf_counter()
    total = 0
    for k in keys:
        total += d[k]
    dict_time = time.perf_counter() - start

    # Bytes access (raw buffer, best cache behavior)
    buf = struct.pack(f">{n}I", *range(n))
    start = time.perf_counter()
    total = 0
    for i in range(0, len(buf), 4):
        total += struct.unpack_from(">I", buf, i)[0]
    bytes_time = time.perf_counter() - start

    return {
        "list_iteration_ms": list_time * 1000,
        "dict_lookup_ms": dict_time * 1000,
        "bytes_unpack_ms": bytes_time * 1000,
        "items": n,
    }


# Memory hierarchy reference latencies (approximate, for teaching)
MEMORY_HIERARCHY = [
    ("L1 cache", "1 ns", 1),
    ("L2 cache", "4 ns", 4),
    ("L3 cache", "12 ns", 12),
    ("RAM", "100 ns", 100),
    ("SSD random read", "100 μs", 100_000),
    ("SSD sequential (4KB)", "25 μs", 25_000),
    ("HDD random read", "10 ms", 10_000_000),
    ("HDD sequential (4KB)", "200 μs", 200_000),
]
