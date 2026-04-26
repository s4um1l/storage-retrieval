"""Chapter 02 demo: O(1) lookups with a hash index, and its limits."""

import os
import tempfile

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.shared import ORDER_SIZE
from orderdb.shared.generators import generate_orders
from orderdb.ch01_flat_file.engine import FlatFileStore
from orderdb.ch02_hash_index.engine import HashIndexedStore


def main() -> None:
    header("Chapter 02", "Hash Indexing — O(1) Point Lookups")

    # ── The Scene ──
    print(
        "The CTO is furious. Order lookups take 47 seconds at peak load.\n"
        "You need a fix — today.\n"
        "\n"
        "Insight: the data file is fine. The problem is FINDING things.\n"
        "What if you kept a map in memory: order_id → file offset?\n"
        "\n"
        "One hash computation. One disk seek. Done.\n"
    )

    sizes = [10_000, 100_000]
    all_orders = generate_orders(max(sizes))

    with tempfile.TemporaryDirectory() as tmpdir:
        for n in sizes:
            section(f"Hash Index vs Flat File at {n:,} orders")

            # ── Flat file (ch01 baseline) ──
            flat_path = os.path.join(tmpdir, f"flat_{n}.dat")
            flat = FlatFileStore(flat_path)
            flat.open(create=True)
            for o in all_orders[:n]:
                flat.append(o)
            flat.sync()

            # ── Hash-indexed store ──
            hash_path = os.path.join(tmpdir, f"hash_{n}.dat")
            store = HashIndexedStore(hash_path)
            store.open(create=True)

            with timed(f"insert {n:,} orders (hash)", count=n) as t:
                for o in all_orders[:n]:
                    store.put(o)
                store.sync()
            print(f"  {t}")

            kv("Index entries:", f"{store.count:,}")
            kv("Index memory:", f"{store.index_memory_bytes / 1024:.1f} KB")

            # ── Point lookup comparison ──
            target_id = n  # worst case for flat file

            with timed(f"flat file: find #{target_id}", count=1) as t_flat:
                flat.find_by_id(target_id)
            print(f"  {t_flat}")

            with timed(f"hash index: get #{target_id}", count=1) as t_hash:
                result = store.get(target_id)
            print(f"  {t_hash}")

            if t_flat.elapsed_s > 0 and t_hash.elapsed_s > 0:
                speedup = t_flat.elapsed_s / t_hash.elapsed_s
                kv("Speedup:", f"{speedup:,.0f}x faster")

            # ── Multiple lookups ──
            import random
            rng = random.Random(42)
            lookup_ids = [rng.randint(1, n) for _ in range(1000)]

            with timed(f"flat file: 1000 random lookups", count=1000) as t_flat:
                for oid in lookup_ids:
                    flat.find_by_id(oid)
            print(f"  {t_flat}")

            with timed(f"hash index: 1000 random lookups", count=1000) as t_hash:
                for oid in lookup_ids:
                    store.get(oid)
            print(f"  {t_hash}")

            flat.close()

            # ── Hint file ──
            if n == max(sizes):
                section("Hint File: Surviving Restarts")

                with timed("save hint file") as t:
                    store.save_hint_file()
                print(f"  {t}")

                hint_size = os.path.getsize(store.hint_path)
                data_size = os.path.getsize(hash_path)
                kv("Data file size:", f"{data_size / 1024:.1f} KB")
                kv("Hint file size:", f"{hint_size / 1024:.1f} KB")

                # Reopen with hint file
                store.close()
                store2 = HashIndexedStore(hash_path)
                with timed("reopen with hint file") as t:
                    store2.open()
                print(f"  {t}")
                kv("Index entries loaded:", f"{store2.count:,}")

                # Compare: reopen without hint file
                os.unlink(store.hint_path)
                store3 = HashIndexedStore(hash_path)
                with timed("reopen without hint (full scan)") as t:
                    store3.open()
                print(f"  {t}")

                store2.close()
                store3.close()
            else:
                store.close()

        # ── The Limits ──
        section("The Limits of Hash Indexing")

        print(
            "Hash indexes are brilliant for point lookups. But:\n"
            "\n"
            "1. NO RANGE QUERIES\n"
            "   'All orders between 2pm and 3pm' requires a full scan.\n"
            "   Hash maps don't preserve order — you can't iterate\n"
            "   from key A to key B.\n"
            "\n"
            "2. ALL KEYS MUST FIT IN RAM\n"
            "   1M orders × ~64 bytes/entry (Python dict) = 64 MB.\n"
            "   10M orders = 640 MB. 100M = 6.4 GB.\n"
            "   Eventually, the index itself needs more RAM than you have.\n"
            "\n"
            "3. CRASH LOSES THE INDEX\n"
            "   The hint file helps, but it's stale the moment you write\n"
            "   a new order. Any orders written after the last hint file\n"
            "   save require a full scan to re-index.\n"
        )

        # ── Trade-offs ──
        section("Trade-offs: Hash Index vs Flat File")

        table(
            ["Metric", "Flat File", "Hash Index"],
            [
                ["Write latency", "O(1)", "O(1) + dict update"],
                ["Point lookup", "O(N) scan", "O(1) hash + 1 read"],
                ["Range query", "O(N) scan", "O(N) scan (no help)"],
                ["Space overhead", "0", "~64 bytes/key (RAM)"],
                ["Crash recovery", "N/A", "Full scan or hint file"],
                ["Memory usage", "O(1)", "O(N) — all keys in RAM"],
            ],
            col_width=18,
        )

        # ── Bridge ──
        section("Next: Chapter 03 — B-Tree Indexing")
        print(
            "We need a data structure that:\n"
            "  • Supports range queries ('all orders from today')\n"
            "  • Lives on disk (not just in RAM)\n"
            "  • Stays balanced as data grows\n"
            "\n"
            "That's a B-tree — the backbone of every relational database.\n"
            "\n"
            "Run: python -m orderdb.ch03_btree\n"
        )


if __name__ == "__main__":
    main()
