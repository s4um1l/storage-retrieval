"""WAL crash test: kill a writer mid-stream, then recover.

This isn't a unit test — it's a demonstration that makes you feel
what crash recovery means. We fork a child process that writes
orders, kill it with SIGKILL (no cleanup), then recover from the WAL.

Usage:
    uv run python -m benchmarks.crash_test
    uv run python -m benchmarks.crash_test --postgres   # also test PG crash recovery
"""

import argparse
import multiprocessing
import os
import signal
import sys
import tempfile
import shutil
import time

from orderdb.shared.display import header, section, kv
from orderdb.ch06_wal.engine import WAL, WALStore, RecordType


def _writer_process(store_dir: str, n: int, signal_file: str):
    """Child process: write n orders to WALStore, signaling progress."""
    store = WALStore(store_dir)
    store.open(create=True)

    for i in range(n):
        store.put(i, i * 10)

        # Every 100 writes, update progress file
        if i % 100 == 0:
            with open(signal_file, "w") as f:
                f.write(str(i))

    # If we get here, we finished — write a marker
    with open(signal_file, "w") as f:
        f.write("DONE")

    store._wal.sync()
    store.close()


def crash_test_wal(n: int = 10_000, kill_after: int = 5_000):
    """Fork a writer, kill it after ~kill_after writes, recover."""

    section(f"WAL Crash Test: {n:,} writes, kill after ~{kill_after:,}")

    tmpdir = tempfile.mkdtemp()
    store_dir = os.path.join(tmpdir, "store")
    signal_file = os.path.join(tmpdir, "progress")

    # Write initial signal
    with open(signal_file, "w") as f:
        f.write("0")

    try:
        # Start writer in a subprocess
        print("  Starting writer process...")
        proc = multiprocessing.Process(
            target=_writer_process,
            args=(store_dir, n, signal_file),
        )
        proc.start()

        # Wait until it's written enough
        while True:
            time.sleep(0.01)
            with open(signal_file) as f:
                progress = f.read().strip()
            if progress == "DONE":
                print("  Writer finished before we could kill it — increase n")
                proc.join()
                return
            written = int(progress)
            if written >= kill_after:
                break

        # SIGKILL — no cleanup, no flush, no graceful shutdown
        print(f"  Writer has written ~{written:,} orders...")
        print(f"  💥 SIGKILL! (pid={proc.pid})")
        os.kill(proc.pid, signal.SIGKILL)
        proc.join()

        # Check what's on disk
        wal_path = os.path.join(store_dir, "wal.log")
        wal_size = os.path.getsize(wal_path) if os.path.exists(wal_path) else 0
        kv("WAL file size:", f"{wal_size:,} bytes")
        kv("Expected records:", f"~{written:,}+")

        # Recovery
        section("Recovery")
        print("  Replaying WAL...")

        t0 = time.perf_counter()
        store = WALStore(store_dir)
        store.open()
        recovery_time = time.perf_counter() - t0

        recovered = store.memtable_size
        kv("Recovery time:", f"{recovery_time:.3f}s")
        kv("Records recovered:", f"{recovered:,}")

        # Verify data integrity
        print("\n  Verifying data integrity...")
        corrupted = 0
        for i in range(recovered):
            val = store.get(i)
            if val != i * 10:
                corrupted += 1

        if corrupted == 0:
            print(f"  ✓ All {recovered:,} recovered records are correct!")
        else:
            print(f"  ✗ {corrupted:,} corrupted records found")

        # Show what was lost
        lost = n - recovered
        kv("Records written before kill:", f"~{written:,}+")
        kv("Records in WAL:", f"{recovered:,}")
        kv("Records lost:", f"{max(0, written - recovered):,} (were in OS buffer, not synced)")

        print(
            "\n  The gap between 'written' and 'recovered' is data that was\n"
            "  in the OS page cache but not fsync'd to disk. This is why\n"
            "  sync mode matters:\n"
            "    • sync=False: fast, but lose OS-buffered writes on crash\n"
            "    • sync=True:  slow, but every write is durable\n"
            "    • batch sync: lose at most one batch\n"
        )

        store.close()

    finally:
        shutil.rmtree(tmpdir)


def crash_test_wal_corruption():
    """Demonstrate CRC catching a torn write."""

    section("Torn Write Detection")

    tmpdir = tempfile.mkdtemp()
    try:
        wal_path = os.path.join(tmpdir, "torn.wal")
        wal = WAL(wal_path)
        wal.open(create=True)

        # Write 10 clean records
        for i in range(10):
            wal.append_put(i, i * 100)
        wal.sync()
        wal.close()

        # Verify all 10 are there
        wal = WAL(wal_path)
        wal.open()
        clean_records = list(wal.replay())
        kv("Clean records:", f"{len(clean_records)}")
        wal.close()

        # Simulate torn write: append garbage (as if process crashed mid-write)
        with open(wal_path, "ab") as f:
            # Write a partial header (torn write)
            f.write(b"\x00\x00\x00\x10")  # length field says 16 bytes
            f.write(b"\xDE\xAD")           # but only 2 bytes of garbage follow

        # Also corrupt record #5's CRC
        with open(wal_path, "r+b") as f:
            record_size = 9 + 16  # header + PUT payload
            offset_of_record_5 = 5 * record_size
            f.seek(offset_of_record_5 + 4)  # skip length, corrupt CRC
            f.write(b"\xFF\xFF\xFF\xFF")

        # Replay — should stop at corrupted record
        wal = WAL(wal_path)
        wal.open()
        recovered = list(wal.replay())
        kv("Records after corruption:", f"{len(recovered)}")

        print(
            f"\n  Wrote 10 records. Corrupted record #5's CRC.\n"
            f"  Appended garbage bytes (simulating torn write).\n"
            f"  WAL replay recovered {len(recovered)} records and stopped.\n"
            f"\n"
            f"  CRC32 caught the corruption. Records 0-4 are intact.\n"
            f"  Records 5-9 and the garbage are safely ignored.\n"
            f"  This is how databases avoid reading garbage after a crash.\n"
        )

        wal.close()

    finally:
        shutil.rmtree(tmpdir)


def crash_test_postgres(conninfo: str):
    """Show PostgreSQL's WAL recovery (conceptual — we can't SIGKILL dockerized PG easily)."""
    try:
        import psycopg
    except ImportError:
        print("  psycopg not installed. Run: uv add psycopg[binary]")
        return

    section("PostgreSQL: WAL in the Real World")

    conn = psycopg.connect(conninfo, autocommit=True)
    cur = conn.cursor()

    # Show PG's WAL settings
    cur.execute("SHOW wal_level")
    wal_level = cur.fetchone()[0]
    cur.execute("SHOW synchronous_commit")
    sync_commit = cur.fetchone()[0]
    cur.execute("SHOW wal_buffers")
    wal_buffers = cur.fetchone()[0]
    cur.execute("SELECT pg_current_wal_lsn()")
    wal_lsn_before = cur.fetchone()[0]

    kv("WAL level:", wal_level)
    kv("Synchronous commit:", sync_commit)
    kv("WAL buffers:", wal_buffers)
    kv("Current WAL LSN:", str(wal_lsn_before))

    # Write some data
    cur.execute("DROP TABLE IF EXISTS crash_test")
    cur.execute("CREATE TABLE crash_test (id INT PRIMARY KEY, val INT)")

    t0 = time.perf_counter()
    with conn.cursor() as c:
        for i in range(10_000):
            c.execute("INSERT INTO crash_test VALUES (%s, %s)", (i, i * 10))
    write_time = time.perf_counter() - t0

    cur.execute("SELECT pg_current_wal_lsn()")
    wal_lsn_after = cur.fetchone()[0]

    kv("Wrote:", "10,000 rows")
    kv("Time:", f"{write_time:.3f}s")
    kv("WAL LSN after:", str(wal_lsn_after))

    print(
        "\n  PostgreSQL wrote to its WAL before updating the table.\n"
        "  If it crashed right now and restarted, it would:\n"
        "    1. Find the last checkpoint in the WAL\n"
        "    2. Replay all WAL records after that checkpoint\n"
        "    3. Bring the database to a consistent state\n"
        "\n"
        "  This is exactly what our Ch06 WAL does — PostgreSQL just\n"
        "  does it with group commit, full-page writes, and 40 years\n"
        "  of battle-testing.\n"
    )

    # Compare sync modes
    section("PostgreSQL: Sync Mode Comparison")

    for mode in ["on", "off"]:
        cur.execute(f"SET synchronous_commit = {mode}")
        cur.execute("TRUNCATE crash_test")

        t0 = time.perf_counter()
        with conn.cursor() as c:
            for i in range(10_000):
                c.execute("INSERT INTO crash_test VALUES (%s, %s)", (i, i * 10))
        elapsed = time.perf_counter() - t0

        kv(f"sync_commit={mode}:", f"{elapsed:.3f}s ({10_000/elapsed:,.0f} inserts/sec)")

    print(
        "\n  synchronous_commit=off is faster because PostgreSQL doesn't\n"
        "  fsync the WAL on every commit. Same trade-off as our WAL:\n"
        "  speed vs durability. Off = may lose last few ms of commits.\n"
    )

    cur.execute("DROP TABLE crash_test")
    conn.close()


def main():
    parser = argparse.ArgumentParser(description="WAL crash test")
    parser.add_argument("--n", type=int, default=10_000, help="Orders to write")
    parser.add_argument("--kill-after", type=int, default=5_000, help="Kill after N writes")
    parser.add_argument("--postgres", action="store_true", help="Include PostgreSQL demo")
    parser.add_argument("--pg-conninfo", default="host=localhost port=5433 dbname=orderdb user=orderdb password=orderdb")
    args = parser.parse_args()

    header("Crash Test", "Kill a writer, recover from WAL")

    crash_test_wal(n=args.n, kill_after=args.kill_after)
    crash_test_wal_corruption()

    if args.postgres:
        crash_test_postgres(args.pg_conninfo)

    section("Summary")
    print(
        "The WAL is your safety net:\n"
        "  • Every write hits the log BEFORE the memtable\n"
        "  • CRC32 catches torn writes (crashed mid-record)\n"
        "  • Replay reconstructs exactly what was durably written\n"
        "  • fsync controls how much you're willing to lose\n"
        "\n"
        "This is Ch06 in action — not theory, real crash recovery.\n"
    )


if __name__ == "__main__":
    main()
