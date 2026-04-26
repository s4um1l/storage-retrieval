"""Chapter 03 demo: B-tree lookups and range queries vs flat file and hash index."""

import os
import tempfile

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.shared import ORDER_SIZE
from orderdb.shared.generators import generate_orders
from orderdb.ch01_flat_file.engine import FlatFileStore
from orderdb.ch03_btree.engine import BTree, MAX_LEAF_KEYS, MAX_INTERNAL_KEYS


def main() -> None:
    header("Chapter 03", "B-Tree Indexing — Sorted, Balanced, On Disk")

    # ── The Scene ──
    print(
        "Your hash index made point lookups instant. The CTO is happy —\n"
        "until the product manager asks:\n"
        "\n"
        '  "Show me all orders from the lunch rush — 12pm to 1pm today."\n'
        "\n"
        "Your hash index can't help. hash(12:00pm) and hash(12:01pm) land\n"
        "in completely different buckets. You're back to scanning everything.\n"
        "\n"
        "You need a SORTED data structure. One where 'all keys between A and B'\n"
        "is a fast operation. And it needs to live on disk — your 10GB of orders\n"
        "won't fit in RAM. Enter the B-tree.\n"
    )

    section("B-Tree Properties")

    kv("Page size:", "4096 bytes")
    kv("Max keys per leaf:", f"{MAX_LEAF_KEYS}")
    kv("Max keys per internal:", f"{MAX_INTERNAL_KEYS}")
    kv("Branching factor:", f"~{MAX_INTERNAL_KEYS}")

    import math
    for n in [1_000, 100_000, 10_000_000, 1_000_000_000]:
        h = math.ceil(math.log(n) / math.log(MAX_INTERNAL_KEYS)) + 1
        kv(f"Height for {n:>13,} keys:", f"{h} levels = {h} page reads")

    print(
        "\nKey insight: a B-tree with 1 BILLION keys is only ~3 levels deep.\n"
        "A lookup reads 3 pages. At 100μs/page, that's 0.3ms. Compare to\n"
        "scanning 1B records (hours) or even binary search on a sorted file\n"
        "(30 page reads for 1B records).\n"
    )

    n = 50_000
    all_orders = generate_orders(n)

    with tempfile.TemporaryDirectory() as tmpdir:
        # ── Build the B-tree ──
        section(f"Building B-Tree index over {n:,} orders")

        # First write orders to a flat file (the data file)
        data_path = os.path.join(tmpdir, "orders.dat")
        store = FlatFileStore(data_path)
        store.open(create=True)
        offsets = []
        for o in all_orders:
            off = store.append(o)
            offsets.append(off)
        store.sync()

        # Build B-tree index: order_id → file offset
        btree_path = os.path.join(tmpdir, "orders.btree")
        bt = BTree(btree_path)
        bt.open(create=True)

        with timed(f"build B-tree ({n:,} inserts)", count=n) as t:
            for i, o in enumerate(all_orders):
                bt.insert(o.order_id, offsets[i])
        bt.sync()
        print(f"  {t}")

        kv("Tree height:", f"{bt.height()}")
        kv("Total pages:", f"{bt._next_free}")

        # ── Point lookups ──
        section("Point Lookups: B-Tree vs Flat File")

        import random
        rng = random.Random(42)
        lookup_ids = [rng.randint(1, n) for _ in range(1000)]

        # Flat file
        with timed("flat file: 1000 lookups", count=1000) as t_flat:
            for oid in lookup_ids:
                store.find_by_id(oid)
        print(f"  {t_flat}")

        # B-tree
        bt.reset_stats()
        with timed("B-tree: 1000 lookups", count=1000) as t_bt:
            for oid in lookup_ids:
                off = bt.search(oid)
                if off is not None:
                    store.read_at(off)
        print(f"  {t_bt}")

        kv("B-tree page reads:", f"{bt.stats['page_reads']:,} ({bt.stats['page_reads']/1000:.1f} per lookup)")

        if t_flat.elapsed_s > 0 and t_bt.elapsed_s > 0:
            kv("Speedup:", f"{t_flat.elapsed_s / t_bt.elapsed_s:.0f}x")

        # ── Range queries ──
        section("Range Queries: the B-Tree's Superpower")

        # Find orders with IDs in a range (simulating "orders from a time range")
        lo, hi = 25_000, 25_100  # 101 orders
        bt.reset_stats()

        with timed(f"B-tree range scan [{lo}..{hi}]") as t:
            results = bt.range_scan(lo, hi)
        print(f"  {t}")
        kv("Results:", f"{len(results)} orders")
        kv("Pages read:", f"{bt.stats['page_reads']}")

        # Flat file range query (for comparison)
        with timed(f"flat file scan for same range") as t2:
            flat_results = [o for o in store.scan_all() if lo <= o.order_id <= hi]
        print(f"  {t2}")

        print(
            f"\n  B-tree reads {bt.stats['page_reads']} pages to find {len(results)} orders.\n"
            f"  Flat file reads every record ({n:,}) to find {len(flat_results)}.\n"
        )

        store.close()
        bt.close()

    # ── Trade-offs ──
    section("Trade-offs: B-Tree vs Hash Index vs Flat File")

    table(
        ["Metric", "Flat File", "Hash Index", "B-Tree"],
        [
            ["Point lookup", "O(N)", "O(1)", "O(log N)"],
            ["Range query", "O(N)", "O(N)", "O(log N + K)"],
            ["Write", "O(1) seq", "O(1) seq", "O(log N) random"],
            ["Space (disk)", "0 extra", "0 extra", "~1.5x data"],
            ["Space (RAM)", "0", "O(N)", "O(1)*"],
            ["Crash safety", "Partial write", "Rebuild", "Page torn write"],
            ["Ordered iter", "No", "No", "Yes"],
        ],
        col_width=14,
    )
    print("\n  * O(1) if only root cached; in practice, top levels cached in OS page cache")

    # ── The Problem with B-Trees ──
    section("The Problem: Write Amplification")

    print(
        "B-trees are great for reads. But look at writes:\n"
        "\n"
        "To insert one order, we might:\n"
        "  1. Read root page (random I/O)\n"
        "  2. Read internal node (random I/O)\n"
        "  3. Read leaf node (random I/O)\n"
        "  4. Write leaf node (random I/O)\n"
        "  5. Maybe split → write 2 more nodes (random I/O)\n"
        "\n"
        "That's 4-6 random I/Os per write. The flat file did 1 sequential write.\n"
        "\n"
        "At delivery rush hour, you're doing 10,000 inserts/second.\n"
        "With B-trees, that's 40,000-60,000 random I/Os/second.\n"
        "An SSD does maybe 50,000-100,000 IOPS. You're at the limit.\n"
    )

    section("Next: Chapter 04 — LSM Trees & SSTables")
    print(
        "We want the READ performance of B-trees (sorted, range queries)\n"
        "with the WRITE performance of flat files (sequential only).\n"
        "\n"
        "LSM trees achieve this: buffer writes in memory, flush sorted\n"
        "runs to disk sequentially, merge in background. Writes are fast.\n"
        "Reads check a few sorted files instead of scanning everything.\n"
        "\n"
        "Run: python -m orderdb.ch04_lsm_tree\n"
    )


if __name__ == "__main__":
    main()
