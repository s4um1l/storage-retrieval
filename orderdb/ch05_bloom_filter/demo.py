"""Chapter 05 demo: Bloom filters reducing LSM read amplification."""

import tempfile
import shutil

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.ch04_lsm_tree.engine import LSMTree
from orderdb.ch05_bloom_filter.engine import BloomFilter


def main() -> None:
    header("Chapter 05", "Bloom Filters — Probabilistic Membership Test")

    print(
        "Your LSM tree writes are blazing fast. But reads are inconsistent.\n"
        "Some lookups are instant (key in memtable). Others are slow —\n"
        "they check every SSTable before concluding the key doesn't exist.\n"
        "\n"
        "With 12 SSTables, a miss reads up to 24 disk blocks. At lunch rush,\n"
        "that's too slow for 'order not found' responses.\n"
        "\n"
        "What if you could ask each SSTable 'does this key exist here?'\n"
        "using a tiny in-memory structure — zero disk I/O?\n"
    )

    # ── Bloom Filter Basics ──
    section("How a Bloom Filter Works")

    bf = BloomFilter(expected_items=1000, false_positive_rate=0.01)
    kv("Expected items:", "1,000")
    kv("Target FP rate:", "1%")
    kv("Bit array size:", f"{bf.num_bits:,} bits ({bf.memory_bytes:,} bytes)")
    kv("Hash functions:", f"{bf.num_hashes}")
    kv("Bits per key:", f"{bf.num_bits / 1000:.1f}")

    print(
        "\n  10 bits per key × 1000 keys = 10,000 bits = 1.2 KB\n"
        "  Compare: a hash map would use 64 KB for the same keys.\n"
    )

    # ── No False Negatives ──
    section("Zero False Negatives (Guaranteed)")

    for i in range(1000):
        bf.add(i)

    false_negatives = sum(1 for i in range(1000) if not bf.might_contain(i))
    kv("Keys added:", "1,000")
    kv("False negatives:", f"{false_negatives} (always 0)")

    # ── False Positive Rate ──
    section("False Positives: Measuring the Error Rate")

    sizes_and_rates = [
        (1_000, 0.1),
        (1_000, 0.01),
        (1_000, 0.001),
        (10_000, 0.01),
        (100_000, 0.01),
    ]

    rows = []
    for n, p in sizes_and_rates:
        bf = BloomFilter(n, p)
        for i in range(n):
            bf.add(i)

        # Measure actual FP rate
        test_n = min(n, 10_000)
        fps = sum(1 for i in range(n, n + test_n) if bf.might_contain(i))
        actual_rate = fps / test_n

        rows.append([
            f"{n:,}",
            f"{p:.1%}",
            f"{bf.num_bits:,}",
            f"{bf.num_hashes}",
            f"{bf.memory_bytes:,}",
            f"{actual_rate:.2%}",
        ])

    table(
        ["Items", "Target FP", "Bits", "Hashes", "Memory (B)", "Actual FP"],
        rows,
        col_width=12,
    )

    # ── Impact on LSM Reads ──
    section("Impact: Bloom Filters + LSM Tree")

    print("Scenario: 50,000 orders across 12 SSTables.\n")

    n = 50_000
    tmpdir = tempfile.mkdtemp()
    try:
        lsm = LSMTree(tmpdir, memtable_size=4096)
        for i in range(n):
            lsm.put(i, i * 10)
        lsm.flush()

        num_sst = lsm.stats["num_sstables"]
        kv("SSTables:", f"{num_sst}")

        # Lookups for keys that DON'T exist (worst case for read amplification)
        import random
        rng = random.Random(42)
        missing_keys = [rng.randint(n + 1, n * 2) for _ in range(1000)]

        # Without bloom filter
        with timed("1000 miss lookups (no bloom filter)", count=1000) as t_no_bf:
            for k in missing_keys:
                lsm.get(k)
        print(f"  {t_no_bf}")
        kv("SSTables checked per miss:", f"{num_sst} (all of them)")

        # With bloom filter (simulated)
        # Build a bloom filter for each SSTable's keys
        bloom_filters: list[BloomFilter] = []
        sst_keys: list[set[int]] = []
        keys_per_sst = n // max(1, num_sst)
        for i in range(num_sst):
            bf = BloomFilter(keys_per_sst, 0.01)
            keys = set()
            for k in range(i * keys_per_sst, min((i + 1) * keys_per_sst, n)):
                bf.add(k)
                keys.add(k)
            bloom_filters.append(bf)
            sst_keys.append(keys)

        # Count how many SSTables we'd skip
        total_checks = 0
        total_skipped = 0
        for k in missing_keys:
            for bf in bloom_filters:
                total_checks += 1
                if not bf.might_contain(k):
                    total_skipped += 1

        skip_rate = total_skipped / total_checks if total_checks > 0 else 0
        kv("Bloom filter skip rate:", f"{skip_rate:.1%}")
        kv("Avg SSTables actually read:", f"{(1 - skip_rate) * num_sst:.1f} (down from {num_sst})")

        bloom_mem = sum(bf.memory_bytes for bf in bloom_filters)
        kv("Total bloom filter memory:", f"{bloom_mem / 1024:.1f} KB")

    finally:
        shutil.rmtree(tmpdir)

    # ── Trade-offs ──
    section("Trade-offs")

    table(
        ["Metric", "Without Bloom", "With Bloom"],
        [
            ["Miss read cost", "Check all SSTables", "~0 (filter says no)"],
            ["Hit read cost", "Same", "Same (+ 1 hash check)"],
            ["Memory", "0", "~10 bits/key"],
            ["False positives", "N/A", "~1% (configurable)"],
            ["False negatives", "N/A", "0% (guaranteed)"],
        ],
        col_width=22,
    )

    print(
        "\n  At 1% FP rate with 1M keys: 1.2 MB of memory.\n"
        "  This saves potentially millions of wasted disk reads per day.\n"
    )

    section("Next: Chapter 06 — Write-Ahead Log (WAL)")
    print(
        "We've optimized reads (B-tree, bloom filters) and writes (LSM tree).\n"
        "But what happens when the process crashes? The memtable is in RAM —\n"
        "it's gone. All unflushed writes are lost.\n"
        "\n"
        "We need a WAL: before writing to the memtable, write to a sequential\n"
        "log on disk. On crash recovery, replay the log to rebuild the memtable.\n"
        "\n"
        "Run: python -m orderdb.ch06_wal\n"
    )


if __name__ == "__main__":
    main()
