"""Chapter 04 demo: LSM tree write performance vs B-tree, with read amplification."""

import os
import tempfile
import shutil

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.shared.generators import generate_orders
from orderdb.ch03_btree.engine import BTree
from orderdb.ch04_lsm_tree.engine import LSMTree


def main() -> None:
    header("Chapter 04", "LSM Trees & SSTables — Fast Writes via Sequential I/O")

    print(
        "Black Friday hit. QuickBite processed 50,000 orders in 4 hours.\n"
        "Your B-tree index held up for reads, but writes were the bottleneck:\n"
        "each insert required 3-4 random I/Os to navigate and update the tree.\n"
        "\n"
        "The insight: what if we BUFFERED writes in memory, then flushed\n"
        "them to disk as a sorted batch? Sequential writes only.\n"
        "\n"
        "That's the LSM tree: writes go to a memtable (RAM), which flushes\n"
        "to SSTables (disk) when full. Reads check memtable, then SSTables.\n"
    )

    n = 50_000
    orders = generate_orders(n)

    tmpdir = tempfile.mkdtemp()
    try:
        # ── Write Performance ──
        section(f"Write Performance: LSM Tree vs B-Tree ({n:,} orders)")

        # B-tree
        bt_path = os.path.join(tmpdir, "orders.btree")
        bt = BTree(bt_path)
        bt.open(create=True)

        with timed(f"B-tree: {n:,} inserts", count=n) as t_bt:
            for i, o in enumerate(orders):
                bt.insert(o.order_id, i)
            bt.sync()
        print(f"  {t_bt}")
        bt.close()

        # LSM tree
        lsm_dir = os.path.join(tmpdir, "lsm")
        lsm = LSMTree(lsm_dir, memtable_size=4096)

        with timed(f"LSM tree: {n:,} inserts", count=n) as t_lsm:
            for i, o in enumerate(orders):
                lsm.put(o.order_id, i)
            lsm.flush()
        print(f"  {t_lsm}")

        if t_bt.elapsed_s > 0:
            kv("LSM write speedup:", f"{t_bt.elapsed_s / t_lsm.elapsed_s:.1f}x")

        kv("SSTables created:", f"{lsm.stats['num_sstables']}")

        # ── Read Performance (before compaction) ──
        section("Read Performance: Before Compaction")

        import random
        rng = random.Random(42)
        lookup_keys = [rng.randint(1, n) for _ in range(1000)]

        with timed("LSM: 1000 lookups (uncompacted)", count=1000) as t:
            for k in lookup_keys:
                lsm.get(k)
        print(f"  {t}")
        kv("SSTables checked per read (worst case):", f"{lsm.stats['num_sstables']}")

        # ── Compaction ──
        section("Compaction: Merging SSTables")

        num_before = lsm.stats["num_sstables"]
        with timed("compact all SSTables") as t:
            lsm.compact()
        print(f"  {t}")
        kv("SSTables before:", f"{num_before}")
        kv("SSTables after:", f"{lsm.stats['num_sstables']}")

        # ── Read Performance (after compaction) ──
        section("Read Performance: After Compaction")

        with timed("LSM: 1000 lookups (compacted)", count=1000) as t:
            for k in lookup_keys:
                lsm.get(k)
        print(f"  {t}")

        # ── Range query ──
        section("Range Query")

        with timed("LSM: range scan [25000..25100]") as t:
            results = lsm.range_scan(25_000, 25_100)
        print(f"  {t}")
        kv("Results:", f"{len(results)}")

        # ── Read Amplification ──
        section("The Problem: Read Amplification")

        print(
            "With 12 SSTables (before compaction), finding a key that\n"
            "exists in the OLDEST SSTable requires checking:\n"
            "  1. Memtable (1 lookup)\n"
            "  2. SSTable #1 (2 reads: index + data block)\n"
            "  3. SSTable #2 (2 reads)\n"
            "  ...\n"
            "  13. SSTable #12 (2 reads) ← finally found!\n"
            "\n"
            "That's 25 reads for one key. This is READ AMPLIFICATION:\n"
            "the ratio of actual I/Os to useful I/Os.\n"
            "\n"
            "Compaction helps (fewer SSTables), but what if we could\n"
            "SKIP SSTables that definitely don't contain our key?\n"
        )

        # ── Trade-offs ──
        section("Trade-offs")

        table(
            ["Metric", "B-Tree", "LSM Tree"],
            [
                ["Write", "O(log N) random", "O(1) amortized seq"],
                ["Point read", "O(log N)", "O(L × log N)*"],
                ["Range query", "O(log N + K)", "O(L × log N + K)*"],
                ["Write amplif.", "Low (1-2x)", "High (compaction)"],
                ["Read amplif.", "1x", "L× (L = #levels)"],
                ["Space amplif.", "~1.5x", "~1.1x (after compact)"],
                ["Crash safety", "Page torn write", "Lost memtable"],
            ],
            col_width=20,
        )
        print("\n  * L = number of SSTable levels; compaction reduces L")

        section("Next: Chapter 05 — Bloom Filters")
        print(
            "Most SSTable checks during a read find nothing — the key\n"
            "isn't there. What if we could ask 'is this key DEFINITELY\n"
            "not in this SSTable?' without reading it?\n"
            "\n"
            "A Bloom filter answers this in O(1) with zero disk I/O.\n"
            "False positives are possible, but false negatives are not.\n"
            "\n"
            "Run: python -m orderdb.ch05_bloom_filter\n"
        )

    finally:
        shutil.rmtree(tmpdir)


if __name__ == "__main__":
    main()
