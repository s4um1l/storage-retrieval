"""Chapter 00 demo: feel the cost of disk I/O and memory access patterns."""

import tempfile
import os
from pathlib import Path

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.shared import serialize_order, ORDER_SIZE
from orderdb.shared.generators import generate_orders
from orderdb.ch00_foundations.engine import (
    PagedFile,
    PAGE_SIZE,
    measure_sequential_vs_random_io,
    measure_access_patterns,
    MEMORY_HIERARCHY,
)


def main() -> None:
    header("Chapter 00", "Foundations — Files, Pages, Disk I/O, Memory Hierarchy")

    # ── The Scene ──
    print(
        "You've just been hired to build the storage backend for QuickBite,\n"
        "a food delivery startup. Your first task: figure out how to store\n"
        "and retrieve order data. Before writing any storage code, you need\n"
        "to understand the hardware you're building on.\n"
        "\n"
        'Your CTO says: "We\'ll have millions of orders. Make it fast."\n'
        "But what does 'fast' mean? Let's measure.\n"
    )

    # ── Memory Hierarchy ──
    section("The Memory Hierarchy: Why Location Matters")

    print("Reference latencies (approximate):\n")
    table(
        ["Level", "Latency", "Relative"],
        [
            [name, latency, f"{ns / 1:.0f}x" if ns >= 1 else "1x"]
            for name, latency, ns in MEMORY_HIERARCHY
        ],
        col_width=22,
    )

    print(
        "\nKey insight: an SSD random read is 100,000x slower than L1 cache.\n"
        "An HDD seek is 10,000,000x slower. Every page we read from disk\n"
        "is enormously expensive compared to a CPU operation.\n"
    )

    # ── Pages ──
    section("Pages: The Unit of Disk I/O")

    kv("Page size:", f"{PAGE_SIZE} bytes")
    kv("Orders per page:", f"{PAGE_SIZE // ORDER_SIZE} (at {ORDER_SIZE} bytes/order)")

    print(
        "\nOperating systems and SSDs don't read individual bytes from disk.\n"
        "They read in pages (typically 4096 bytes). Even if you want one\n"
        f"order ({ORDER_SIZE} bytes), you read a full {PAGE_SIZE}-byte page.\n"
        "\nThis means: packing more useful data per page = fewer reads = faster.\n"
    )

    # ── PagedFile Demo ──
    section("PagedFile: Reading and Writing Pages")

    with tempfile.NamedTemporaryFile(delete=False, suffix=".db") as tmp:
        tmp_path = tmp.name

    try:
        pf = PagedFile(tmp_path)
        pf.open(create=True)

        # Write 10 pages of orders
        orders = generate_orders(10 * (PAGE_SIZE // ORDER_SIZE))
        orders_per_page = PAGE_SIZE // ORDER_SIZE

        with timed("write 10 pages", count=10) as t:
            for page_num in range(10):
                page_data = b""
                for i in range(orders_per_page):
                    idx = page_num * orders_per_page + i
                    if idx < len(orders):
                        page_data += serialize_order(orders[idx])
                # Pad to full page
                page_data += b"\x00" * (PAGE_SIZE - len(page_data))
                pf.write_page(page_num, page_data)
            pf.sync()
        print(f"  {t}")

        with timed("read 10 pages sequentially", count=10) as t:
            for page_num in range(10):
                pf.read_page(page_num)
        print(f"  {t}")

        pf.close()
    finally:
        os.unlink(tmp_path)

    # ── Sequential vs Random I/O ──
    section("Sequential vs Random I/O: The Critical Difference")

    print("Reading 1,000 pages in order vs shuffled...\n")
    seq_mbps, rand_mbps = measure_sequential_vs_random_io(1000)

    kv("Sequential throughput:", f"{seq_mbps:,.0f} MB/s")
    kv("Random throughput:", f"{rand_mbps:,.0f} MB/s")
    if rand_mbps > 0:
        kv("Sequential advantage:", f"{seq_mbps / rand_mbps:.1f}x faster")

    print(
        "\nOn an SSD the gap might be 2-5x. On a spinning disk, 50-100x.\n"
        "This is why B-trees (ch03) try to keep related data on nearby pages,\n"
        "and why LSM trees (ch04) only do sequential writes.\n"
    )

    # ── Memory Access Patterns ──
    section("Memory Access Patterns: Cache Lines Matter")

    print("Accessing 1M items via different data structures...\n")
    results = measure_access_patterns()

    kv("List iteration:", f"{results['list_iteration_ms']:.1f} ms")
    kv("Dict lookups:", f"{results['dict_lookup_ms']:.1f} ms")
    kv("Bytes unpacking:", f"{results['bytes_unpack_ms']:.1f} ms")

    print(
        "\nContiguous memory (list, bytes) is faster because of CPU cache lines.\n"
        "The CPU fetches 64 bytes at a time — if your data is contiguous,\n"
        "subsequent accesses hit the cache instead of going to RAM.\n"
    )

    # ── Key Takeaways ──
    section("Takeaways for Storage Engine Design")

    print(
        "1. MINIMIZE DISK READS: Each page read is ~100μs (SSD). A query\n"
        "   reading 1000 pages takes 0.1 seconds just in I/O.\n"
        "\n"
        "2. PREFER SEQUENTIAL I/O: Reading pages in order is much faster\n"
        "   than seeking to random locations.\n"
        "\n"
        "3. PACK DATA TIGHTLY: More orders per page = fewer pages to read.\n"
        f"   At {ORDER_SIZE} bytes/order, we fit {PAGE_SIZE // ORDER_SIZE} orders per page.\n"
        "\n"
        "4. KEEP HOT DATA IN MEMORY: RAM is 1000x faster than SSD.\n"
        "   Indexes that fit in RAM avoid disk entirely.\n"
        "\n"
        "5. RESPECT CACHE LINES: Contiguous data structures outperform\n"
        "   pointer-heavy ones for sequential access.\n"
    )

    # ── Bridge to Chapter 01 ──
    section("Next: Chapter 01 — Flat File Storage")
    print(
        "Now that we understand pages and I/O costs, let's build the\n"
        "simplest possible storage engine: append orders to a file,\n"
        "scan the whole file to find them.\n"
        "\n"
        "Run: python -m orderdb.ch01_flat_file\n"
    )


if __name__ == "__main__":
    main()
