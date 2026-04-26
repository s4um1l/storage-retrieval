"""Chapter 01 demo: feel the pain of O(N) scans at scale."""

import os
import tempfile

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.shared import ORDER_SIZE
from orderdb.shared.generators import generate_orders
from orderdb.ch00_foundations.engine import PAGE_SIZE
from orderdb.ch01_flat_file.engine import FlatFileStore


def main() -> None:
    header("Chapter 01", "Flat File Storage — Append-Only, Full Scan")

    # ── The Scene ──
    print(
        "QuickBite launches! Orders start flowing in. You implement the\n"
        "simplest possible storage: append each order to a file.\n"
        "\n"
        "For the first week, everything is great. A hundred orders a day,\n"
        "lookups are instant. Your CTO is happy.\n"
        "\n"
        "Then the restaurant onboards a popular chain. Then another.\n"
        "Let's see what happens as the data grows.\n"
    )

    # ── Setup ──
    section("Writing Orders")

    sizes = [1_000, 10_000, 100_000]
    all_orders = generate_orders(max(sizes))

    with tempfile.NamedTemporaryFile(delete=False, suffix=".dat") as tmp:
        tmp_path = tmp.name

    try:
        for n in sizes:
            store = FlatFileStore(tmp_path)
            store.open(create=True)

            with timed(f"append {n:,} orders", count=n) as t:
                for order in all_orders[:n]:
                    store.append(order)
                store.sync()
            print(f"  {t}")

            file_size = os.path.getsize(tmp_path)
            kv(f"  File size ({n:,} orders):", f"{file_size / 1024:.1f} KB")

            # ── Point Lookup ──
            section(f"Point Lookup: find_by_id in {n:,} orders")

            # Worst case: look for the last order
            target_id = n
            with timed(f"find order #{target_id}", count=1) as t:
                result = store.find_by_id(target_id)
            print(f"  {t}")
            if result:
                kv("  Found:", f"Order #{result.order_id}, ${result.total_cents/100:.2f}")
            kv("  Records scanned:", f"~{n:,} (worst case)")
            kv("  Bytes read:", f"~{n * ORDER_SIZE / 1024:.0f} KB")
            pages_read = (n * ORDER_SIZE + PAGE_SIZE - 1) // PAGE_SIZE
            kv("  Pages read:", f"~{pages_read:,}")

            # ── Range Query ──
            if n >= 10_000:
                section(f"Range Query: orders from restaurant #1 in {n:,} orders")

                with timed("find by restaurant", count=1) as t:
                    results = store.find_by_restaurant(1)
                print(f"  {t}")
                kv("  Matching orders:", f"{len(results):,}")
                kv("  Records scanned:", f"{n:,} (every single one)")

            store.close()

        # ── The Breaking Point ──
        section("The Breaking Point")

        print(
            f"At 100,000 orders:\n"
            f"  • A single lookup scans up to {100_000 * ORDER_SIZE / (1024*1024):.1f} MB\n"
            f"  • That's {(100_000 * ORDER_SIZE + PAGE_SIZE - 1) // PAGE_SIZE:,} page reads\n"
            f"  • At 100μs per page (SSD), that's {((100_000 * ORDER_SIZE + PAGE_SIZE - 1) // PAGE_SIZE) * 100 / 1_000_000:.2f} seconds\n"
            f"\n"
            f"At 1,000,000 orders (one month of a popular platform):\n"
            f"  • A single lookup scans {1_000_000 * ORDER_SIZE / (1024*1024):.0f} MB\n"
            f"  • Estimated time: {((1_000_000 * ORDER_SIZE + PAGE_SIZE - 1) // PAGE_SIZE) * 100 / 1_000_000:.1f} seconds\n"
            f"\n"
            f"Your CTO calls: 'The order status page is taking 47 seconds to load!'\n"
        )

        # ── Trade-offs ──
        section("Trade-offs: Flat File Storage")

        table(
            ["Metric", "Flat File", "Notes"],
            [
                ["Write latency", "O(1) append", "Sequential write — fast"],
                ["Point lookup", "O(N) scan", "Must read entire file"],
                ["Range query", "O(N) scan", "Must read entire file"],
                ["Space overhead", "0 bytes", "No metadata at all"],
                ["Crash safety", "Partial write", "Last record may be torn"],
                ["Memory usage", "O(1)", "Streams through file"],
            ],
            col_width=16,
        )

        # ── Bridge ──
        section("Next: Chapter 02 — Hash Indexing")
        print(
            "We need a shortcut. What if we kept a map in memory:\n"
            "  order_id → file offset\n"
            "\n"
            "Then finding an order is one hash lookup + one disk read.\n"
            "O(1) instead of O(N). That's a hash index.\n"
            "\n"
            "Run: python -m orderdb.ch02_hash_index\n"
        )

    finally:
        os.unlink(tmp_path)


if __name__ == "__main__":
    main()
