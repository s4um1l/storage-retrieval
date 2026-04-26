"""Chapter 06 demo: WAL for crash recovery, durability vs performance trade-off."""

import os
import tempfile
import shutil

from orderdb.shared.display import header, section, kv, table
from orderdb.shared.timer import timed
from orderdb.ch06_wal.engine import WAL, WALStore, RecordType


def main() -> None:
    header("Chapter 06", "Write-Ahead Log — Crash Recovery")

    print(
        "3am. The QuickBite server process crashes. When it restarts, the\n"
        "memtable is gone — it was in RAM. The last 4,096 orders (one full\n"
        "memtable) are lost. Customers call: 'I placed an order but it\n"
        "disappeared!'\n"
        "\n"
        "The fix: before writing to the memtable, write to a log on disk.\n"
        "If we crash, replay the log to reconstruct the memtable.\n"
        "\n"
        "This is the Write-Ahead Log — the foundation of every durable\n"
        "database. PostgreSQL has one. MySQL has one. SQLite has one.\n"
    )

    tmpdir = tempfile.mkdtemp()
    try:
        # ── WAL Record Format ──
        section("WAL Record Format")

        print(
            "Each WAL record:\n"
            "  [length: 4B][crc32: 4B][type: 1B][data: variable]\n"
            "\n"
            "  PUT record:    9B header + 16B payload (key + value) = 25B\n"
            "  DELETE record:  9B header + 8B payload (key) = 17B\n"
            "  CHECKPOINT:     9B header + 0B payload = 9B\n"
            "\n"
            "The CRC32 protects against torn writes. If the process crashed\n"
            "mid-write, the CRC won't match, and we stop replay there.\n"
        )

        # ── Write Performance ──
        section("Write Performance: WAL Overhead")

        wal_path = os.path.join(tmpdir, "perf.wal")

        # Without sync (just write to OS buffer)
        wal = WAL(wal_path)
        wal.open(create=True)
        n = 50_000

        with timed(f"{n:,} WAL writes (no sync)", count=n) as t_nosync:
            for i in range(n):
                wal.append_put(i, i * 10)
        print(f"  {t_nosync}")
        wal.close()

        # With sync every write (maximum durability)
        wal = WAL(wal_path)
        wal.open(create=True)
        n_sync = 1000

        with timed(f"{n_sync:,} WAL writes (sync each)", count=n_sync) as t_sync:
            for i in range(n_sync):
                wal.append_put(i, i * 10, sync=True)
        print(f"  {t_sync}")
        wal.close()

        # With batch sync
        wal = WAL(wal_path)
        wal.open(create=True)

        with timed(f"{n:,} WAL writes (batch sync)", count=n) as t_batch:
            for i in range(n):
                wal.append_put(i, i * 10)
                if i % 100 == 99:
                    wal.sync()
        print(f"  {t_batch}")

        kv("WAL file size:", f"{wal.size / 1024:.1f} KB ({wal.size / n:.0f} bytes/record)")
        wal.close()

        print(
            "\nSync modes are a durability vs performance trade-off:\n"
            "  • No sync: fastest, but can lose data if OS crashes\n"
            "  • Sync each: slowest, but every write is durable\n"
            "  • Batch sync: middle ground — lose at most 100 writes\n"
        )

        # ── Crash Recovery Demo ──
        section("Crash Recovery Simulation")

        store_dir = os.path.join(tmpdir, "store")
        store = WALStore(store_dir)
        store.open(create=True)

        print("Writing 100 orders...")
        for i in range(100):
            store.put(i, i * 10)

        kv("Memtable size:", f"{store.memtable_size}")
        kv("WAL size:", f"{store.wal_size} bytes")

        # Verify data is there
        assert store.get(50) == 500
        print("  ✓ Order #50 found (value=500)")

        # Simulate crash: just close the WAL, don't flush memtable
        print("\n  💥 CRASH! Process killed. Memtable lost.\n")
        store._wal.sync()
        store._wal.close()

        # Recovery
        print("Recovering from WAL...")
        store2 = WALStore(store_dir)
        with timed("WAL replay (100 records)") as t:
            store2.open()
        print(f"  {t}")

        kv("Memtable size after recovery:", f"{store2.memtable_size}")
        result = store2.get(50)
        assert result == 500
        print(f"  ✓ Order #50 recovered (value={result})")

        # Verify all data
        all_ok = all(store2.get(i) == i * 10 for i in range(100))
        print(f"  ✓ All 100 orders recovered: {all_ok}")

        store2.close()

        # ── Larger Recovery ──
        section("Recovery at Scale")

        store_dir2 = os.path.join(tmpdir, "store2")
        store = WALStore(store_dir2)
        store.open(create=True)

        n_recovery = 50_000
        for i in range(n_recovery):
            store.put(i, i * 10)
        store._wal.sync()

        kv("WAL size:", f"{store.wal_size / 1024:.1f} KB")
        store._wal.close()

        store2 = WALStore(store_dir2)
        with timed(f"WAL replay ({n_recovery:,} records)") as t:
            store2.open()
        print(f"  {t}")

        # Spot check
        assert store2.get(25000) == 250000
        print(f"  ✓ Spot check passed")
        store2.close()

        # ── CRC Corruption Detection ──
        section("Corruption Detection")

        wal_path2 = os.path.join(tmpdir, "corrupt.wal")
        wal = WAL(wal_path2)
        wal.open(create=True)
        wal.append_put(1, 100)
        wal.append_put(2, 200)
        wal.append_put(3, 300)
        wal.sync()
        wal.close()

        # Corrupt the second record
        with open(wal_path2, "r+b") as f:
            f.seek(25 + 4)  # second record, corrupt CRC
            f.write(b"\xff\xff\xff\xff")

        wal2 = WAL(wal_path2)
        wal2.open()
        records = list(wal2.replay())
        kv("Records written:", "3")
        kv("Records recovered:", f"{len(records)} (corruption detected at record 2)")
        print("  CRC mismatch stops replay — prevents reading garbage data")
        wal2.close()

        # ── Trade-offs ──
        section("Trade-offs")

        table(
            ["Metric", "No WAL", "WAL (no sync)", "WAL (sync)"],
            [
                ["Write speed", "Fastest", "~Same", "10-100x slower"],
                ["Crash safety", "Lose memtable", "Lose OS buffer", "Fully durable"],
                ["Disk usage", "0 extra", "+1x memtable", "+1x memtable"],
                ["Recovery time", "N/A", "Replay log", "Replay log"],
            ],
            col_width=16,
        )

        section("Next: Chapter 07 — MVCC (Multi-Version Concurrency Control)")
        print(
            "Our storage engine is now crash-safe for a single writer.\n"
            "But what about concurrent access? If one thread is writing\n"
            "an order while another reads it, the reader might see a\n"
            "half-written record.\n"
            "\n"
            "MVCC solves this: keep multiple versions of each key.\n"
            "Readers see a consistent snapshot without blocking writers.\n"
            "\n"
            "Run: python -m orderdb.ch07_mvcc\n"
        )

    finally:
        shutil.rmtree(tmpdir)


if __name__ == "__main__":
    main()
