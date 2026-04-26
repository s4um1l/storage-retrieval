"""Chapter 10 demo: Query Planning & Optimization — how databases choose execution plans."""

from orderdb.shared.display import header, section, kv, table
from orderdb.ch10_query_planning.engine import (
    Column,
    CostEstimator,
    FullScanPlan,
    HashJoinPlan,
    NestedLoopJoinPlan,
    Op,
    Predicate,
    Query,
    QueryPlanner,
    SortMergeJoinPlan,
    Table,
)


def main() -> None:
    header("Chapter 10", "Query Planning & Optimization")

    # ── The Scene ──
    print(
        "Wednesday, 3 PM. The analytics team runs a dashboard query that joins\n"
        "the users table (100K rows) with the orders table (500K rows). The\n"
        "query takes 47 seconds. A developer adds a WHERE clause filtering to\n"
        "a single user_id, but the query still takes 12 seconds — the database\n"
        "is doing a full scan instead of using the index.\n"
        "\n"
        "Why? The database has a query planner that estimates costs and picks\n"
        "an execution plan. Understanding how it works lets you write queries\n"
        "the planner can optimize — and know when to override it.\n"
    )

    # ── Setup ──
    users = Table(
        name="users",
        num_rows=100_000,
        columns=[
            Column(name="id", num_distinct=100_000, min_value=1, max_value=100_000),
            Column(name="age", num_distinct=80, min_value=0, max_value=100),
            Column(name="country", num_distinct=200, min_value=0, max_value=200),
            Column(name="status", num_distinct=3, min_value=0, max_value=3),
        ],
    )

    orders = Table(
        name="orders",
        num_rows=500_000,
        columns=[
            Column(name="id", num_distinct=500_000, min_value=1, max_value=500_000),
            Column(name="user_id", num_distinct=100_000, min_value=1, max_value=100_000),
            Column(name="amount", num_distinct=10_000, min_value=0, max_value=10_000),
        ],
    )

    estimator = CostEstimator()
    planner = QueryPlanner()

    # ── Selectivity ──
    section("Selectivity Estimation")

    print(
        "Selectivity = fraction of rows a predicate matches.\n"
        "The planner uses column statistics to estimate this.\n"
    )

    predicates = [
        ("id = 42", Predicate("id", Op.EQ, 42)),
        ("status = 1", Predicate("status", Op.EQ, 1)),
        ("age < 20", Predicate("age", Op.LT, 20)),
        ("age > 80", Predicate("age", Op.GT, 80)),
        ("age BETWEEN 25 AND 35", Predicate("age", Op.BETWEEN, (25, 35))),
    ]

    table(
        ["Predicate", "Selectivity", "Est. Rows"],
        [
            [
                label,
                f"{estimator.selectivity(pred, users):.6f}",
                f"{estimator.selectivity(pred, users) * users.num_rows:,.0f}",
            ]
            for label, pred in predicates
        ],
        col_width=22,
    )

    # ── Cost: Scan vs Index ──
    section("Full Scan vs Index Scan")

    print(
        f"Users table: {users.num_rows:,} rows, {users.num_pages:,} pages\n"
    )

    full_cost = estimator.estimate_scan_cost(users)
    kv("Full scan cost:", f"{full_cost:,.0f} pages")

    print()
    print("Index scan cost at different selectivities:\n")

    sel_points = [0.0001, 0.001, 0.01, 0.05, 0.1, 0.25, 0.5, 0.9]
    table(
        ["Selectivity", "Index Cost", "Full Scan Cost", "Winner"],
        [
            [
                f"{s:.2%}",
                f"{estimator.estimate_index_cost(users, s):,.1f}",
                f"{full_cost:,.0f}",
                "Index" if estimator.estimate_index_cost(users, s) < full_cost else "Full Scan",
            ]
            for s in sel_points
        ],
        col_width=16,
    )

    print()
    print(
        "Rule of thumb: index scan wins when selectivity < ~5-10%.\n"
        "Above that, the random I/O of index lookups costs more than\n"
        "the sequential I/O of a full scan.\n"
    )

    # ── Planner decides ──
    section("Planner in Action")

    test_queries = [
        ("SELECT * FROM users WHERE id = 42", Predicate("id", Op.EQ, 42)),
        ("SELECT * FROM users WHERE status = 1", Predicate("status", Op.EQ, 1)),
        ("SELECT * FROM users WHERE age < 10", Predicate("age", Op.LT, 10)),
        ("SELECT * FROM users WHERE age > 5", Predicate("age", Op.GT, 5)),
    ]

    for query_str, pred in test_queries:
        plan = planner.plan_select(users, [pred], indexes=["id", "age", "status"])
        kv(f"{query_str}:", f"{plan.describe()} (cost={plan.cost:,.1f})")

    # ── Join Strategies ──
    section("Join Strategy Comparison")

    print(
        f"Joining users ({users.num_rows:,} rows) with orders ({orders.num_rows:,} rows):\n"
    )

    left_scan = FullScanPlan(table=users)
    right_scan = FullScanPlan(table=orders)

    nl = NestedLoopJoinPlan(left=left_scan, right=right_scan, join_column="user_id")
    nl.cost = estimator.estimate_join_cost(nl)

    hj = HashJoinPlan(left=left_scan, right=right_scan, join_column="user_id")
    hj.cost = estimator.estimate_join_cost(hj)

    sm = SortMergeJoinPlan(left=left_scan, right=right_scan, join_column="user_id")
    sm.cost = estimator.estimate_join_cost(sm)

    table(
        ["Join Method", "Cost (pages)", "Description"],
        [
            ["Nested Loop", f"{nl.cost:,.0f}", "For each left row, scan all right rows"],
            ["Hash Join", f"{hj.cost:,.0f}", "Build hash table, probe once per row"],
            ["Sort-Merge", f"{sm.cost:,.0f}", "Sort both sides, merge in order"],
        ],
        col_width=24,
    )

    print()
    best = planner.plan_join(users, orders, "user_id")
    kv("Planner chooses:", f"{type(best).__name__} (cost={best.cost:,.1f})")

    # ── Trade-offs ──
    section("Trade-offs Summary")

    table(
        ["Strategy", "Best When", "Worst When", "Memory"],
        [
            ["Full Scan", "Low selectivity", "Highly selective", "Minimal"],
            ["Index Scan", "Highly selective", "Most rows match", "Minimal"],
            ["Nested Loop", "Tiny left table", "Large tables", "Minimal"],
            ["Hash Join", "Equi-joins, RAM", "No memory", "O(smaller)"],
            ["Sort-Merge", "Pre-sorted data", "Random order", "O(N log N)"],
        ],
        col_width=20,
    )

    # ── Bridge ──
    section("Next: Chapter 11")
    print(
        "The query planner picks the cheapest plan based on statistics.\n"
        "But what if the statistics are stale? What if the data distribution\n"
        "is skewed? Production databases use histograms, sampling, and\n"
        "adaptive re-planning to handle these cases.\n"
        "\n"
        "Run: python -m orderdb.ch11_...\n"
    )


if __name__ == "__main__":
    main()
