"""Tests for Chapter 10: Query Planning & Optimization."""

import math

from orderdb.ch10_query_planning.engine import (
    Column,
    CostEstimator,
    FullScanPlan,
    HashJoinPlan,
    IndexScanPlan,
    NestedLoopJoinPlan,
    Op,
    Predicate,
    Query,
    QueryPlanner,
    SortMergeJoinPlan,
    Table,
)


# ── Helpers ──

def make_users_table(num_rows: int = 100_000) -> Table:
    """A users table with typical column stats."""
    return Table(
        name="users",
        num_rows=num_rows,
        columns=[
            Column(name="id", num_distinct=num_rows, min_value=1, max_value=num_rows),
            Column(name="age", num_distinct=80, min_value=0, max_value=100),
            Column(name="country", num_distinct=200, min_value=0, max_value=200),
            Column(name="status", num_distinct=3, min_value=0, max_value=3),
        ],
    )


def make_orders_table(num_rows: int = 500_000) -> Table:
    return Table(
        name="orders",
        num_rows=num_rows,
        columns=[
            Column(name="id", num_distinct=num_rows, min_value=1, max_value=num_rows),
            Column(name="user_id", num_distinct=100_000, min_value=1, max_value=100_000),
            Column(name="amount", num_distinct=10_000, min_value=0, max_value=10_000),
        ],
    )


# ── Selectivity ──

class TestSelectivity:
    def test_equality_selectivity(self) -> None:
        """EQ selectivity = 1 / num_distinct."""
        table = make_users_table()
        pred = Predicate("id", Op.EQ, 42)
        sel = CostEstimator.selectivity(pred, table)
        assert sel == 1.0 / 100_000

    def test_equality_low_cardinality(self) -> None:
        """EQ on a column with 3 distinct values -> ~33%."""
        table = make_users_table()
        pred = Predicate("status", Op.EQ, 1)
        sel = CostEstimator.selectivity(pred, table)
        assert abs(sel - 1.0 / 3) < 1e-9

    def test_range_lt(self) -> None:
        """age < 20 on range [0, 100] -> 20%."""
        table = make_users_table()
        pred = Predicate("age", Op.LT, 20)
        sel = CostEstimator.selectivity(pred, table)
        assert abs(sel - 0.2) < 1e-9

    def test_range_gt(self) -> None:
        """age > 80 on range [0, 100] -> 20%."""
        table = make_users_table()
        pred = Predicate("age", Op.GT, 80)
        sel = CostEstimator.selectivity(pred, table)
        assert abs(sel - 0.2) < 1e-9

    def test_between(self) -> None:
        """age BETWEEN 20 AND 40 on range [0, 100] -> 20%."""
        table = make_users_table()
        pred = Predicate("age", Op.BETWEEN, (20, 40))
        sel = CostEstimator.selectivity(pred, table)
        assert abs(sel - 0.2) < 1e-9

    def test_unknown_column_defaults_to_half(self) -> None:
        """Missing column stats -> 50% selectivity."""
        table = make_users_table()
        pred = Predicate("nonexistent", Op.EQ, 42)
        sel = CostEstimator.selectivity(pred, table)
        assert sel == 0.5

    def test_selectivity_clamped(self) -> None:
        """Selectivity never exceeds [0, 1]."""
        table = make_users_table()
        pred = Predicate("age", Op.LT, 200)  # way beyond max
        sel = CostEstimator.selectivity(pred, table)
        assert 0.0 <= sel <= 1.0


# ── Scan Costs ──

class TestScanCosts:
    def test_full_scan_cost(self) -> None:
        """Full scan cost = num_pages."""
        table = make_users_table(100_000)
        cost = CostEstimator.estimate_scan_cost(table)
        assert cost == table.num_pages  # 1000 pages

    def test_index_cheaper_for_selective_query(self) -> None:
        """Index scan is cheaper than full scan when selectivity is low."""
        table = make_users_table(100_000)
        sel = 0.01  # 1% of rows
        full_cost = CostEstimator.estimate_scan_cost(table)
        idx_cost = CostEstimator.estimate_index_cost(table, sel)
        assert idx_cost < full_cost

    def test_full_scan_cheaper_for_unselective_query(self) -> None:
        """Full scan is cheaper when selectivity is high (most rows match)."""
        table = make_users_table(100_000)
        sel = 0.9  # 90% of rows
        full_cost = CostEstimator.estimate_scan_cost(table)
        idx_cost = CostEstimator.estimate_index_cost(table, sel)
        # Index scan at 90% selectivity reads ~900 leaf pages + tree depth
        # Full scan reads 1000 pages — should be cheaper or very close
        assert full_cost <= idx_cost

    def test_index_cost_includes_tree_depth(self) -> None:
        """Index cost includes B-tree traversal depth."""
        table = make_users_table(100_000)
        sel = 0.0  # no matching rows
        idx_cost = CostEstimator.estimate_index_cost(table, sel)
        expected_depth = math.log2(100_000)
        assert abs(idx_cost - expected_depth) < 1e-9


# ── Join Costs ──

class TestJoinCosts:
    def test_nested_loop_cost(self) -> None:
        """NL join cost = left_pages + left_rows * right_pages."""
        users = make_users_table(10_000)  # 100 pages
        orders = make_orders_table(50_000)  # 500 pages
        nl = NestedLoopJoinPlan(
            left=FullScanPlan(table=users),
            right=FullScanPlan(table=orders),
            join_column="user_id",
        )
        cost = CostEstimator.estimate_join_cost(nl)
        expected = 100 + 10_000 * 500  # 5_000_100
        assert cost == expected

    def test_hash_join_cost(self) -> None:
        """Hash join cost = (left_pages + right_pages) * 1.5."""
        users = make_users_table(10_000)
        orders = make_orders_table(50_000)
        hj = HashJoinPlan(
            left=FullScanPlan(table=users),
            right=FullScanPlan(table=orders),
            join_column="user_id",
        )
        cost = CostEstimator.estimate_join_cost(hj)
        expected = (100 + 500) * 1.5  # 900
        assert cost == expected

    def test_hash_join_much_cheaper_than_nested_loop(self) -> None:
        """Hash join should be orders of magnitude cheaper than NL."""
        users = make_users_table(10_000)
        orders = make_orders_table(50_000)
        left = FullScanPlan(table=users)
        right = FullScanPlan(table=orders)

        nl = NestedLoopJoinPlan(left=left, right=right, join_column="id")
        hj = HashJoinPlan(left=left, right=right, join_column="id")
        nl_cost = CostEstimator.estimate_join_cost(nl)
        hj_cost = CostEstimator.estimate_join_cost(hj)
        assert hj_cost < nl_cost / 1000

    def test_sort_merge_between_nl_and_hash(self) -> None:
        """Sort-merge cost is between NL and hash for large tables."""
        users = make_users_table(10_000)
        orders = make_orders_table(50_000)
        left = FullScanPlan(table=users)
        right = FullScanPlan(table=orders)

        nl = NestedLoopJoinPlan(left=left, right=right, join_column="id")
        hj = HashJoinPlan(left=left, right=right, join_column="id")
        sm = SortMergeJoinPlan(left=left, right=right, join_column="id")

        nl_cost = CostEstimator.estimate_join_cost(nl)
        hj_cost = CostEstimator.estimate_join_cost(hj)
        sm_cost = CostEstimator.estimate_join_cost(sm)

        assert hj_cost < sm_cost < nl_cost


# ── Planner: Select ──

class TestPlanSelect:
    def test_chooses_index_for_selective_query(self) -> None:
        """Optimizer picks index scan for a highly selective predicate."""
        table = make_users_table(100_000)
        pred = Predicate("id", Op.EQ, 42)  # selectivity = 1/100000
        planner = QueryPlanner()
        plan = planner.plan_select(table, [pred], indexes=["id"])
        assert isinstance(plan, IndexScanPlan)
        assert plan.index_column == "id"

    def test_chooses_full_scan_for_unselective_query(self) -> None:
        """Optimizer picks full scan when predicate matches most rows."""
        table = make_users_table(100_000)
        pred = Predicate("status", Op.EQ, 1)  # selectivity = 1/3 ~ 33%
        planner = QueryPlanner()
        plan = planner.plan_select(table, [pred], indexes=["status"])
        assert isinstance(plan, FullScanPlan)

    def test_chooses_full_scan_when_no_index(self) -> None:
        """Without an index, always full scan."""
        table = make_users_table(100_000)
        pred = Predicate("id", Op.EQ, 42)
        planner = QueryPlanner()
        plan = planner.plan_select(table, [pred], indexes=[])
        assert isinstance(plan, FullScanPlan)

    def test_picks_best_index_among_multiple(self) -> None:
        """When multiple indexes exist, pick the one with lowest cost."""
        table = make_users_table(100_000)
        preds = [
            Predicate("id", Op.EQ, 42),       # sel = 1/100000 (very selective)
            Predicate("status", Op.EQ, 1),     # sel = 1/3 (not selective)
        ]
        planner = QueryPlanner()
        plan = planner.plan_select(table, preds, indexes=["id", "status"])
        assert isinstance(plan, IndexScanPlan)
        assert plan.index_column == "id"


# ── Planner: Join ──

class TestPlanJoin:
    def test_optimizer_picks_hash_join(self) -> None:
        """For large tables, hash join should win over NL and sort-merge."""
        users = make_users_table(100_000)
        orders = make_orders_table(500_000)
        planner = QueryPlanner()
        plan = planner.plan_join(users, orders, "user_id")
        assert isinstance(plan, HashJoinPlan)

    def test_forced_nested_loop(self) -> None:
        """Can force a specific join method."""
        users = make_users_table(100)
        orders = make_orders_table(100)
        planner = QueryPlanner()
        plan = planner.plan_join(users, orders, "user_id", method="nested_loop")
        assert isinstance(plan, NestedLoopJoinPlan)

    def test_forced_sort_merge(self) -> None:
        users = make_users_table(100)
        orders = make_orders_table(100)
        planner = QueryPlanner()
        plan = planner.plan_join(users, orders, "user_id", method="sort_merge")
        assert isinstance(plan, SortMergeJoinPlan)


# ── Optimizer (full query) ──

class TestOptimize:
    def test_single_table_query(self) -> None:
        """Optimize a single-table query with a selective predicate."""
        table = make_users_table(100_000)
        query = Query(
            tables=[table],
            predicates=[Predicate("id", Op.EQ, 42)],
            indexes=["id"],
        )
        planner = QueryPlanner()
        plan = planner.optimize(query)
        assert isinstance(plan, IndexScanPlan)

    def test_two_table_join_query(self) -> None:
        """Optimize a two-table join query."""
        users = make_users_table(100_000)
        orders = make_orders_table(500_000)
        query = Query(
            tables=[users, orders],
            join_column="user_id",
            indexes=["id"],
        )
        planner = QueryPlanner()
        plan = planner.optimize(query)
        assert isinstance(plan, (HashJoinPlan, SortMergeJoinPlan, NestedLoopJoinPlan))
        # Hash join should win for these table sizes
        assert isinstance(plan, HashJoinPlan)

    def test_plan_has_cost(self) -> None:
        """Every plan returned by the optimizer has a cost > 0."""
        table = make_users_table(100_000)
        query = Query(tables=[table], predicates=[], indexes=[])
        planner = QueryPlanner()
        plan = planner.optimize(query)
        assert plan.cost > 0


# ── Plan Descriptions ──

class TestPlanDescriptions:
    def test_full_scan_describe(self) -> None:
        table = Table(name="users", num_rows=100)
        plan = FullScanPlan(table=table)
        assert "FullScan" in plan.describe()
        assert "users" in plan.describe()

    def test_index_scan_describe(self) -> None:
        table = Table(name="users", num_rows=100)
        pred = Predicate("id", Op.EQ, 42)
        plan = IndexScanPlan(table=table, index_column="id", predicate=pred)
        assert "IndexScan" in plan.describe()
        assert "id" in plan.describe()

    def test_join_describe(self) -> None:
        t1 = Table(name="a", num_rows=10)
        t2 = Table(name="b", num_rows=10)
        plan = HashJoinPlan(
            left=FullScanPlan(table=t1),
            right=FullScanPlan(table=t2),
            join_column="x",
        )
        desc = plan.describe()
        assert "HashJoin" in desc
        assert "x" in desc
