"""Cross-chapter benchmark: same workload, every engine, one table.

Runs the same 100K-order workload against:
  - Ch01: Flat file (append + full scan)
  - Ch02: Hash index (append + O(1) lookup)
  - Ch03: B-tree (insert + range scan)
  - Ch04: LSM tree (put + get + range scan)
  - PostgreSQL 16 (via psycopg, if available)

This is the benchmark that makes you FEEL the trade-offs.

Usage:
    uv run python -m benchmarks.run              # without PostgreSQL
    uv run python -m benchmarks.run --postgres    # with PostgreSQL (needs docker-compose up)
"""

import argparse
import os
import random
import sys
import tempfile
import shutil
import time

from orderdb.shared.generators import generate_orders
from orderdb.shared.serialization import serialize_order, ORDER_SIZE
from orderdb.shared.display import header, section, table


def bench_flat_file(orders, lookup_ids, range_lo, range_hi, tmpdir):
    from orderdb.ch01_flat_file.engine import FlatFileStore

    path = os.path.join(tmpdir, "flat.dat")
    store = FlatFileStore(path)
    store.open(create=True)

    # Writes
    t0 = time.perf_counter()
    for o in orders:
        store.append(o)
    store.sync()
    write_s = time.perf_counter() - t0

    # Point lookups
    t0 = time.perf_counter()
    for oid in lookup_ids:
        store.find_by_id(oid)
    read_s = time.perf_counter() - t0

    # Range query (by order_id, simulated via full scan)
    t0 = time.perf_counter()
    results = [o for o in store.scan_all() if range_lo <= o.order_id <= range_hi]
    range_s = time.perf_counter() - t0

    store.close()
    return write_s, read_s, range_s, len(results)


def bench_hash_index(orders, lookup_ids, range_lo, range_hi, tmpdir):
    from orderdb.ch02_hash_index.engine import HashIndexedStore

    path = os.path.join(tmpdir, "hash.dat")
    store = HashIndexedStore(path)
    store.open(create=True)

    # Writes
    t0 = time.perf_counter()
    for o in orders:
        store.put(o)
    store.sync()
    write_s = time.perf_counter() - t0

    # Point lookups
    t0 = time.perf_counter()
    for oid in lookup_ids:
        store.get(oid)
    read_s = time.perf_counter() - t0

    # Range query — hash can't help, full scan
    t0 = time.perf_counter()
    results = [o for o in store.scan_all() if range_lo <= o.order_id <= range_hi]
    range_s = time.perf_counter() - t0

    store.close()
    return write_s, read_s, range_s, len(results)


def bench_btree(orders, lookup_ids, range_lo, range_hi, tmpdir):
    from orderdb.ch01_flat_file.engine import FlatFileStore
    from orderdb.ch03_btree.engine import BTree

    data_path = os.path.join(tmpdir, "btree_data.dat")
    idx_path = os.path.join(tmpdir, "btree.idx")

    store = FlatFileStore(data_path)
    store.open(create=True)
    bt = BTree(idx_path)
    bt.open(create=True)

    # Writes: append to data file + insert into B-tree
    t0 = time.perf_counter()
    for o in orders:
        offset = store.append(o)
        bt.insert(o.order_id, offset)
    store.sync()
    bt.sync()
    write_s = time.perf_counter() - t0

    # Point lookups: B-tree search + data file read
    t0 = time.perf_counter()
    for oid in lookup_ids:
        offset = bt.search(oid)
        if offset is not None:
            store.read_at(offset)
    read_s = time.perf_counter() - t0

    # Range query via B-tree leaf chain
    t0 = time.perf_counter()
    results = bt.range_scan(range_lo, range_hi)
    range_s = time.perf_counter() - t0

    store.close()
    bt.close()
    return write_s, read_s, range_s, len(results)


def bench_lsm(orders, lookup_ids, range_lo, range_hi, tmpdir):
    from orderdb.ch04_lsm_tree.engine import LSMTree

    lsm_dir = os.path.join(tmpdir, "lsm")
    lsm = LSMTree(lsm_dir, memtable_size=4096)

    # Writes
    t0 = time.perf_counter()
    for i, o in enumerate(orders):
        lsm.put(o.order_id, i)
    lsm.flush()
    write_s = time.perf_counter() - t0

    # Compact before reads (realistic — you wouldn't read uncompacted in prod)
    lsm.compact()

    # Point lookups
    t0 = time.perf_counter()
    for oid in lookup_ids:
        lsm.get(oid)
    read_s = time.perf_counter() - t0

    # Range query
    t0 = time.perf_counter()
    results = lsm.range_scan(range_lo, range_hi)
    range_s = time.perf_counter() - t0

    return write_s, read_s, range_s, len(results)


def bench_postgres(orders, lookup_ids, range_lo, range_hi, conninfo):
    """Benchmark against real PostgreSQL. Requires psycopg."""
    try:
        import psycopg
    except ImportError:
        print("  psycopg not installed. Run: uv add psycopg[binary]")
        return None

    conn = psycopg.connect(conninfo, autocommit=True)
    cur = conn.cursor()

    # Setup
    cur.execute("DROP TABLE IF EXISTS orders")
    cur.execute("""
        CREATE TABLE orders (
            order_id    BIGINT PRIMARY KEY,
            customer_id INTEGER,
            restaurant_id INTEGER,
            ts          DOUBLE PRECISION,
            total_cents INTEGER,
            status      SMALLINT,
            item_count  SMALLINT,
            delivery_zone SMALLINT
        )
    """)

    # Writes (batch insert for fair comparison — PG would be absurdly slow with 100K individual INSERTs over the wire)
    t0 = time.perf_counter()
    with conn.cursor() as c:
        with c.copy("COPY orders (order_id, customer_id, restaurant_id, ts, total_cents, status, item_count, delivery_zone) FROM STDIN") as copy:
            for o in orders:
                copy.write_row((
                    o.order_id, o.customer_id, o.restaurant_id,
                    o.timestamp, o.total_cents, int(o.status),
                    o.item_count, o.delivery_zone,
                ))
    write_s = time.perf_counter() - t0

    # Point lookups (individual SELECT by PK)
    t0 = time.perf_counter()
    for oid in lookup_ids:
        cur.execute("SELECT * FROM orders WHERE order_id = %s", (oid,))
        cur.fetchone()
    read_s = time.perf_counter() - t0

    # Range query
    t0 = time.perf_counter()
    cur.execute(
        "SELECT * FROM orders WHERE order_id BETWEEN %s AND %s",
        (range_lo, range_hi),
    )
    results = cur.fetchall()
    range_s = time.perf_counter() - t0

    cur.execute("DROP TABLE orders")
    conn.close()
    return write_s, read_s, range_s, len(results)


def main():
    parser = argparse.ArgumentParser(description="Cross-chapter benchmark")
    parser.add_argument("--n", type=int, default=100_000, help="Number of orders")
    parser.add_argument("--lookups", type=int, default=1_000, help="Number of point lookups")
    parser.add_argument("--postgres", action="store_true", help="Include PostgreSQL benchmark")
    parser.add_argument("--pg-conninfo", default="host=localhost port=5433 dbname=orderdb user=orderdb password=orderdb",
                        help="PostgreSQL connection string")
    args = parser.parse_args()

    n = args.n
    num_lookups = args.lookups

    header("Benchmark", f"Same workload, every engine — {n:,} orders")

    print(
        f"Workload:\n"
        f"  • {n:,} order inserts\n"
        f"  • {num_lookups:,} random point lookups\n"
        f"  • 1 range query (order IDs {n//2}..{n//2 + 100})\n"
    )

    # Generate data
    section("Generating data")
    t0 = time.perf_counter()
    orders = generate_orders(n)
    print(f"  Generated {n:,} orders in {time.perf_counter() - t0:.2f}s")

    rng = random.Random(42)
    lookup_ids = [rng.randint(1, n) for _ in range(num_lookups)]
    range_lo = n // 2
    range_hi = n // 2 + 100

    tmpdir = tempfile.mkdtemp()

    results = {}

    try:
        # Flat file
        section("Ch01: Flat File")
        w, r, rq, rc = bench_flat_file(orders, lookup_ids, range_lo, range_hi, tmpdir)
        results["Flat File"] = (w, r, rq, rc)
        print(f"  Write: {w:.3f}s  |  {num_lookups} lookups: {r:.3f}s  |  Range: {rq:.3f}s ({rc} results)")

        # Hash index
        section("Ch02: Hash Index")
        w, r, rq, rc = bench_hash_index(orders, lookup_ids, range_lo, range_hi, tmpdir)
        results["Hash Index"] = (w, r, rq, rc)
        print(f"  Write: {w:.3f}s  |  {num_lookups} lookups: {r:.3f}s  |  Range: {rq:.3f}s ({rc} results)")

        # B-tree
        section("Ch03: B-Tree")
        w, r, rq, rc = bench_btree(orders, lookup_ids, range_lo, range_hi, tmpdir)
        results["B-Tree"] = (w, r, rq, rc)
        print(f"  Write: {w:.3f}s  |  {num_lookups} lookups: {r:.3f}s  |  Range: {rq:.3f}s ({rc} results)")

        # LSM tree
        section("Ch04: LSM Tree")
        w, r, rq, rc = bench_lsm(orders, lookup_ids, range_lo, range_hi, tmpdir)
        results["LSM Tree"] = (w, r, rq, rc)
        print(f"  Write: {w:.3f}s  |  {num_lookups} lookups: {r:.3f}s  |  Range: {rq:.3f}s ({rc} results)")

        # PostgreSQL
        if args.postgres:
            section("PostgreSQL 16")
            pg_result = bench_postgres(orders, lookup_ids, range_lo, range_hi, args.pg_conninfo)
            if pg_result:
                w, r, rq, rc = pg_result
                results["PostgreSQL"] = (w, r, rq, rc)
                print(f"  Write: {w:.3f}s  |  {num_lookups} lookups: {r:.3f}s  |  Range: {rq:.3f}s ({rc} results)")

        # Comparison table
        section("Results")

        rows = []
        for name, (w, r, rq, rc) in results.items():
            rows.append([
                name,
                f"{w:.3f}s",
                f"{n/w:,.0f}/s",
                f"{r:.3f}s",
                f"{r/num_lookups*1_000_000:.0f}μs",
                f"{rq:.4f}s",
            ])

        table(
            ["Engine", "Write", "Write/s", f"{num_lookups} Reads", "μs/read", "Range"],
            rows,
            col_width=14,
        )

        # Speedup table
        if "Flat File" in results:
            section("Speedup vs Flat File")
            flat_w, flat_r, flat_rq, _ = results["Flat File"]
            speedup_rows = []
            for name, (w, r, rq, rc) in results.items():
                speedup_rows.append([
                    name,
                    f"{flat_w/w:.1f}x" if w > 0 else "—",
                    f"{flat_r/r:.0f}x" if r > 0 else "—",
                    f"{flat_rq/rq:.0f}x" if rq > 0 else "—",
                ])
            table(
                ["Engine", "Write", "Read", "Range"],
                speedup_rows,
                col_width=14,
            )

        section("What This Tells You")
        print(
            "• Flat file writes are fast (sequential append) but reads are brutal.\n"
            "• Hash index makes point reads instant but can't help with ranges.\n"
            "• B-tree handles both reads and ranges but writes pay random I/O.\n"
            "• LSM tree writes fast (sequential) with decent reads after compaction.\n"
        )
        if "PostgreSQL" in results:
            print(
                "• PostgreSQL uses B-tree indexes + buffer pool + WAL + MVCC.\n"
                "  It's the combination of everything we built, battle-tested.\n"
                "  COPY is fast (bulk load); individual INSERTs would be slower.\n"
            )

    finally:
        shutil.rmtree(tmpdir)


if __name__ == "__main__":
    main()
