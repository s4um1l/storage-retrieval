"""Chapter 07 demo: MVCC — snapshot isolation, version chains, and GC."""

from orderdb.shared.display import header, section, kv, table
from orderdb.ch07_mvcc.engine import MVCCStore


def main() -> None:
    header("Chapter 07", "MVCC — Multi-Version Concurrency Control")

    print(
        "Friday night. QuickBite is running a flash sale. Thousands of readers\n"
        "are loading the menu while the owner updates prices in real time.\n"
        "\n"
        "With a single-version store, readers would see torn state: some items\n"
        "at old prices, some at new. Or worse, the database locks the entire\n"
        "menu for every write, and readers stall.\n"
        "\n"
        "MVCC solves this: keep multiple versions of each key. Each reader sees\n"
        "a consistent snapshot as of its start time. Writers never block readers.\n"
        "Readers never block writers.\n"
    )

    # ── Snapshot Isolation ──
    section("Snapshot Isolation Demo")

    store = MVCCStore()

    t1 = store.begin_txn()
    store.put(t1, "pizza", 12)
    store.put(t1, "burger", 8)
    store.put(t1, "soda", 3)
    print(f"Txn {t1}: Initial menu — pizza=$12, burger=$8, soda=$3")

    t_reader = store.begin_txn()
    print(f"\nTxn {t_reader}: Customer opens the menu (snapshot taken)")

    t_writer = store.begin_txn()
    store.put(t_writer, "pizza", 15)
    store.put(t_writer, "burger", 10)
    store.put(t_writer, "soda", 4)
    print(f"Txn {t_writer}: Owner updates prices — pizza=$15, burger=$10, soda=$4")

    print(f"\nWhat does each transaction see?")
    print()
    kv(f"  Txn {t_reader} (customer) pizza:", f"${store.get(t_reader, 'pizza')}")
    kv(f"  Txn {t_reader} (customer) burger:", f"${store.get(t_reader, 'burger')}")
    kv(f"  Txn {t_reader} (customer) soda:", f"${store.get(t_reader, 'soda')}")
    print()
    kv(f"  Txn {t_writer} (owner) pizza:", f"${store.get(t_writer, 'pizza')}")
    kv(f"  Txn {t_writer} (owner) burger:", f"${store.get(t_writer, 'burger')}")
    kv(f"  Txn {t_writer} (owner) soda:", f"${store.get(t_writer, 'soda')}")
    print()
    print(
        "The customer sees the old prices (consistent snapshot).\n"
        "The owner sees the new prices. Neither blocks the other.\n"
    )

    # ── Version Chains ──
    section("Version Chains")

    store2 = MVCCStore()
    txns = []
    for i, price in enumerate([10, 12, 15, 18, 20]):
        t = store2.begin_txn()
        store2.put(t, "pizza", price)
        txns.append(t)

    print("Five price updates to 'pizza':\n")
    chain = store2.get_chain("pizza")
    for v in chain:
        print(f"  txn={v.txn_id}  value=${v.value}  {'(tombstone)' if v.is_deleted else ''}")

    kv("\nTotal versions:", str(store2.version_count("pizza")))
    print()
    print("Each txn sees the correct version:")
    for t in txns:
        print(f"  Txn {t} sees pizza = ${store2.get(t, 'pizza')}")

    # ── Range Scan with Visibility ──
    section("Range Scan with Version Visibility")

    store3 = MVCCStore()
    t1 = store3.begin_txn()
    for item, price in [("burger", 8), ("fries", 4), ("pizza", 12), ("soda", 3), ("wings", 9)]:
        store3.put(t1, item, price)

    t_snap = store3.begin_txn()

    t_update = store3.begin_txn()
    store3.put(t_update, "pizza", 15)
    store3.delete(t_update, "fries")
    store3.put(t_update, "nachos", 7)

    print("Old snapshot scan (b..z):")
    for key, val in store3.scan(t_snap, "b", "z"):
        print(f"  {key}: ${val}")

    print("\nNew snapshot scan (b..z):")
    for key, val in store3.scan(t_update, "b", "z"):
        print(f"  {key}: ${val}")

    print(
        "\nOld snapshot: sees fries, old pizza price, no nachos.\n"
        "New snapshot: fries deleted, new pizza price, nachos added.\n"
    )

    # ── Garbage Collection ──
    section("Garbage Collection")

    store4 = MVCCStore()
    for i in range(10):
        t = store4.begin_txn()
        store4.put(t, "counter", i)

    kv("Versions before GC:", str(store4.version_count("counter")))
    kv("Total versions (all keys):", str(store4.total_versions()))

    # Simulate: oldest active txn is 8 (so versions 1-6 below it,
    # keep 7 as base, prune 1-6)
    pruned = store4.gc(oldest_active_txn=8)
    kv("Oldest active txn:", "8")
    kv("Versions pruned:", str(pruned))
    kv("Versions after GC:", str(store4.version_count("counter")))

    print()
    print("Remaining chain:")
    for v in store4.get_chain("counter"):
        print(f"  txn={v.txn_id}  value={v.value}")

    print(
        "\nGC keeps versions still needed by active readers, plus one base\n"
        "version. Without GC, version chains grow without bound.\n"
    )

    # ── Trade-offs ──
    section("Trade-offs: MVCC vs Locking")

    table(
        ["Metric", "MVCC", "Pessimistic Locking"],
        [
            ["Read blocking", "Never", "Blocked by writers"],
            ["Write blocking", "Never by readers", "Blocked by readers"],
            ["Consistency", "Snapshot isolation", "Serializable"],
            ["Storage overhead", "Multiple versions", "Single version"],
            ["GC needed", "Yes", "No"],
            ["Complexity", "Version chains", "Lock manager"],
            ["Throughput", "High (read-heavy)", "Lower contention"],
        ],
        col_width=22,
    )

    # ── Bridge ──
    section("Next: Chapter 08 — Sharding")
    print(
        "MVCC handles concurrency on a single node. But what happens when\n"
        "our data outgrows one machine? We need to split it across multiple\n"
        "nodes — this is sharding.\n"
        "\n"
        "How do you decide which shard gets which key? What happens when\n"
        "a shard gets too hot? How do you rebalance without downtime?\n"
        "\n"
        "Run: python -m orderdb.ch08_sharding\n"
    )


if __name__ == "__main__":
    main()
