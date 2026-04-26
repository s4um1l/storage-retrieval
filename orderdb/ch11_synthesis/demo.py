"""Chapter 11 demo: The full OrderDB synthesis — looking back at the journey."""

import tempfile
import shutil

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.ch11_synthesis.engine import (
    OrderDB,
    PROFILES,
    DECISION_MATRIX,
    recommend,
)


def main() -> None:
    header("Chapter 11", "Synthesis — The Complete OrderDB")

    print(
        "You started with a flat file and an angry restaurant owner whose\n"
        "orders kept getting lost. Now you have a storage engine with crash\n"
        "recovery, sorted indexes, bloom filters, and a WAL. Every piece\n"
        "exists because a real problem demanded it.\n"
        "\n"
        "This chapter composes everything into one engine and builds the\n"
        "decision framework: when to use what, and why.\n"
    )

    # ── Architecture Overview ──
    section("Architecture: How the Pieces Fit")

    print(
        "  Write path:\n"
        "    Client -> WAL (ch06) -> Memtable (ch04) -> SSTable (ch04)\n"
        "                                                  |\n"
        "                                            Bloom filter (ch05)\n"
        "\n"
        "  Read path:\n"
        "    Client -> Memtable -> Bloom check -> SSTable (newest first)\n"
        "\n"
        "  Secondary index:\n"
        "    B-tree (ch03) maps secondary keys to primary keys\n"
        "\n"
        "  Crash recovery:\n"
        "    Replay WAL -> Rebuild Memtable -> Resume operations\n"
        "\n"
        "  Concurrency:  MVCC (ch07) for snapshot isolation\n"
        "  Scale-out:    Sharding (ch08) + Replication (ch09)\n"
        "  Optimization: Query planner (ch10) picks the best access path\n"
    )

    # ── Full OrderDB Demo ──
    section("Full OrderDB Demo")

    tmpdir = tempfile.mkdtemp()
    try:
        db = OrderDB(tmpdir, profile="balanced")
        db.open(create=True)

        # Put orders
        print("Inserting 500 orders...")
        with timed("500 puts", count=500) as t:
            for i in range(500):
                db.execute("put", key=i, value=i * 10)
        print(f"  {t}")

        # Get orders
        print("\nReading back 500 orders...")
        with timed("500 gets", count=500) as t:
            for i in range(500):
                val = db.execute("get", key=i)
                assert val == i * 10, f"Expected {i*10}, got {val}"
        print(f"  {t}")

        # Scan
        print("\nRange scan [100, 110]...")
        results = db.execute("scan", lo=100, hi=110)
        for k, v in results:
            print(f"  order #{k} -> value {v}")

        # Stats
        print()
        stats = db.execute("stats")
        for k, v in sorted(stats.items()):
            kv(f"{k}:", str(v))

        db.close()

        # ── Configuration Profiles ──
        section("Configuration Profiles")

        print("OrderDB ships with three profiles that tune the engine\n"
              "for different workload patterns:\n")

        for name, config in PROFILES.items():
            print(f"  [{name}]")
            kv("memtable_size:", str(config["memtable_size"]))
            kv("bloom_fp_rate:", str(config["bloom_filter_fp_rate"]))
            kv("compaction_threshold:", str(config["compaction_threshold"]))
            print(f"    {config['description']}")
            print()

        # ── Decision Framework ──
        section("Decision Framework: When to Use What")

        print(
            "The hardest part of database engineering is not implementing\n"
            "any single structure. It's choosing the right combination.\n"
            "Here's the framework:\n"
        )

        # Show recommendations for common scenarios
        scenarios = [
            ("E-commerce (many reads, range queries, large)", 10.0, True, "large", "strong"),
            ("IoT sensor ingest (write-heavy, time-range queries)", 0.1, True, "large", "strong"),
            ("Session cache (read-heavy, point lookups, small)", 20.0, False, "small", "eventual"),
            ("Event log (write-heavy, rarely read)", 0.01, False, "large", "eventual"),
        ]

        for label, rw, rng, size, cons in scenarios:
            print(f"  Scenario: {label}")
            rec = recommend(rw, rng, size, cons)
            for line in rec.split("\n"):
                print(f"    {line}")
            print()

        # ── Comparison Matrix ──
        section("Complete Comparison Matrix")

        table(
            ["Chapter", "Structure", "Writes", "Reads", "Range", "Space"],
            [
                ["ch01 Flat File", "Append log", "O(1)", "O(N)", "O(N)", "1x"],
                ["ch02 Hash Index", "Hash table", "O(1)", "O(1)*", "O(N)", "keys in RAM"],
                ["ch03 B-Tree", "Balanced tree", "O(log N)", "O(log N)", "O(log N+k)", "1.5x"],
                ["ch04 LSM Tree", "Memtable+SST", "O(1) amort", "O(log N)*", "O(N)*", "1x + levels"],
                ["ch05 Bloom", "Bit array", "O(k)", "O(k)", "N/A", "~10 bits/key"],
                ["ch06 WAL", "Append log", "O(1)", "N/A", "N/A", "+WAL size"],
            ],
            col_width=15,
        )

        print("\n  * = amortized or with caveats. See each chapter for details.\n")

        # ── When to Use What ──
        section("When to Use What: Quick Guide")

        table(
            ["If you need...", "Use this", "Example"],
            [
                ["Fast point reads", "Hash index (ch02)", "Redis, Memcached"],
                ["Sorted data / ranges", "B-tree (ch03)", "PostgreSQL, MySQL"],
                ["Fast writes", "LSM tree (ch04)", "RocksDB, Cassandra"],
                ["Skip disk reads", "Bloom filter (ch05)", "LevelDB, HBase"],
                ["Crash recovery", "WAL (ch06)", "Every serious DB"],
                ["Concurrent reads", "MVCC (ch07)", "PostgreSQL, MySQL"],
                ["Horizontal scale", "Sharding (ch08)", "MongoDB, Vitess"],
                ["High availability", "Replication (ch09)", "PostgreSQL, etcd"],
                ["Query optimization", "Planner (ch10)", "PostgreSQL, MySQL"],
            ],
            col_width=22,
        )

        # ── Real-World Database Mapping ──
        section("Real-World Database Mapping")

        print("Every production database composes the same primitives:\n")

        table(
            ["Database", "Storage Engine", "Key Chapters"],
            [
                ["PostgreSQL", "B-tree + WAL + MVCC", "ch03, ch06, ch07"],
                ["MySQL/InnoDB", "B-tree + WAL + MVCC", "ch03, ch06, ch07"],
                ["SQLite", "B-tree + WAL", "ch03, ch06"],
                ["RocksDB", "LSM + Bloom + WAL", "ch04, ch05, ch06"],
                ["LevelDB", "LSM + Bloom + WAL", "ch04, ch05, ch06"],
                ["Cassandra", "LSM + Bloom + WAL", "ch04, ch05, ch06"],
                ["Redis", "Hash table (in-RAM)", "ch02"],
                ["MongoDB", "B-tree (WiredTiger)", "ch03, ch06, ch07"],
                ["CockroachDB", "LSM (Pebble) + Raft", "ch04, ch06, ch09"],
                ["TiDB", "LSM (RocksDB) + Raft", "ch04, ch06, ch09"],
            ],
            col_width=22,
        )

        # ── Closing ──
        section("The Journey")

        print(
            "Chapter 00: You learned that disks think in pages, not bytes.\n"
            "Chapter 01: You appended orders to a flat file. O(N) reads.\n"
            "Chapter 02: A hash index gave O(1) lookups but no ordering.\n"
            "Chapter 03: A B-tree gave O(log N) everything, sorted.\n"
            "Chapter 04: An LSM tree traded read speed for write speed.\n"
            "Chapter 05: Bloom filters said 'definitely not here' in O(k).\n"
            "Chapter 06: A WAL made writes crash-safe. No more lost orders.\n"
            "Chapter 07: MVCC let readers and writers coexist.\n"
            "Chapter 08: Sharding split data across machines.\n"
            "Chapter 09: Replication kept copies in sync.\n"
            "Chapter 10: A query planner chose the fastest path.\n"
            "Chapter 11: You composed it all into OrderDB.\n"
            "\n"
            "Every real database is a combination of these ideas. Now you\n"
            "know what lives inside them, and when to reach for which tool.\n"
        )

    finally:
        shutil.rmtree(tmpdir)


if __name__ == "__main__":
    main()
