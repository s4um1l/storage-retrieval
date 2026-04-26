"""Query planning and cost-based optimization engine.

The query planner decides *how* to execute a query — which indexes to use,
which join algorithm to pick, and in what order to access tables. It does
this by estimating the cost of each candidate plan and choosing the cheapest.

Key concepts:
    Selectivity — fraction of rows a predicate matches (0.0 to 1.0).
    Cost — estimated number of disk pages (I/O operations) a plan requires.
    Plan nodes — tree of operations: scans, index lookups, joins.

Cost model assumptions:
    - A page holds ~100 rows (configurable via ROWS_PER_PAGE).
    - B-tree index depth is log2(num_rows) levels.
    - Hash join builds an in-memory hash table, then probes it.
    - Sort-merge join sorts both sides, then merges.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Union


# ── Constants ──

ROWS_PER_PAGE = 100


# ── Metadata ──

@dataclass
class Column:
    """Column-level statistics used for selectivity estimation."""
    name: str
    num_distinct: int = 100
    min_value: float = 0.0
    max_value: float = 1000.0


@dataclass
class Table:
    """Table metadata: name, row count, columns, and page count."""
    name: str
    num_rows: int
    columns: list[Column] = field(default_factory=list)

    @property
    def num_pages(self) -> int:
        """Number of disk pages this table occupies."""
        return max(1, math.ceil(self.num_rows / ROWS_PER_PAGE))

    def get_column(self, col_name: str) -> Column | None:
        """Look up a column by name."""
        for c in self.columns:
            if c.name == col_name:
                return c
        return None


# ── Predicates ──

class Op(Enum):
    """Comparison operators for WHERE clauses."""
    EQ = "="
    LT = "<"
    GT = ">"
    LE = "<="
    GE = ">="
    BETWEEN = "BETWEEN"


@dataclass
class Predicate:
    """A single WHERE-clause condition: column op value.

    For BETWEEN, value should be a (low, high) tuple.
    """
    column: str
    op: Op
    value: Any


# ── Plan Nodes ──

@dataclass
class FullScanPlan:
    """Sequential scan of every row in a table."""
    table: Table
    cost: float = 0.0

    def describe(self) -> str:
        return f"FullScan({self.table.name})"


@dataclass
class IndexScanPlan:
    """B-tree index lookup on a single column."""
    table: Table
    index_column: str
    predicate: Predicate
    cost: float = 0.0

    def describe(self) -> str:
        return (
            f"IndexScan({self.table.name}.{self.index_column} "
            f"{self.predicate.op.value} {self.predicate.value})"
        )


@dataclass
class NestedLoopJoinPlan:
    """Nested-loop join: for each row in left, scan all of right. O(N*M)."""
    left: FullScanPlan | IndexScanPlan
    right: FullScanPlan | IndexScanPlan
    join_column: str
    cost: float = 0.0

    def describe(self) -> str:
        return (
            f"NestedLoopJoin(left={self.left.describe()}, "
            f"right={self.right.describe()}, on={self.join_column})"
        )


@dataclass
class HashJoinPlan:
    """Hash join: build hash table on smaller side, probe with larger. O(N+M)."""
    left: FullScanPlan | IndexScanPlan
    right: FullScanPlan | IndexScanPlan
    join_column: str
    cost: float = 0.0

    def describe(self) -> str:
        return (
            f"HashJoin(left={self.left.describe()}, "
            f"right={self.right.describe()}, on={self.join_column})"
        )


@dataclass
class SortMergeJoinPlan:
    """Sort-merge join: sort both sides, then merge. O(N log N + M log M)."""
    left: FullScanPlan | IndexScanPlan
    right: FullScanPlan | IndexScanPlan
    join_column: str
    cost: float = 0.0

    def describe(self) -> str:
        return (
            f"SortMergeJoin(left={self.left.describe()}, "
            f"right={self.right.describe()}, on={self.join_column})"
        )


# Type alias for any plan node
PlanNode = Union[
    FullScanPlan,
    IndexScanPlan,
    NestedLoopJoinPlan,
    HashJoinPlan,
    SortMergeJoinPlan,
]

JoinPlan = Union[NestedLoopJoinPlan, HashJoinPlan, SortMergeJoinPlan]


# ── Cost Estimator ──

class CostEstimator:
    """Estimates the I/O cost (in pages) of executing a plan node.

    The cost model is deliberately simplified for teaching purposes:
    - Full scan cost = number of pages in the table.
    - Index scan cost = B-tree depth + selectivity * pages.
    - Join costs model the dominant I/O pattern of each algorithm.
    """

    @staticmethod
    def estimate_scan_cost(table: Table) -> float:
        """Cost of a full sequential scan: read every page."""
        return float(table.num_pages)

    @staticmethod
    def estimate_index_cost(table: Table, selectivity: float) -> float:
        """Cost of a B-tree index scan.

        B-tree traversal (log2 of rows for depth) plus the fraction of
        data pages we need to read.  Each fetched row is a random I/O
        (modeled as 4x the cost of a sequential page read) because the
        rows are scattered across the heap.
        """
        if table.num_rows == 0:
            return 1.0
        tree_depth = max(1.0, math.log2(table.num_rows))
        # Random I/O penalty: each fetched page costs ~4x a sequential page
        RANDOM_IO_FACTOR = 4.0
        fetched_pages = selectivity * table.num_pages
        return tree_depth + fetched_pages * RANDOM_IO_FACTOR

    @staticmethod
    def selectivity(predicate: Predicate, table: Table) -> float:
        """Estimate the fraction of rows matching a predicate.

        Uses column statistics (num_distinct, min, max) for estimation:
        - EQ:  1 / num_distinct
        - Range (<, >, <=, >=): fraction of the value range covered
        - BETWEEN: (high - low) / range
        """
        col = table.get_column(predicate.column)
        if col is None:
            # No stats — assume 50% selectivity
            return 0.5

        value_range = col.max_value - col.min_value
        if value_range <= 0:
            return 1.0

        if predicate.op == Op.EQ:
            return 1.0 / col.num_distinct

        if predicate.op == Op.LT:
            frac = (predicate.value - col.min_value) / value_range
            return max(0.0, min(1.0, frac))

        if predicate.op == Op.LE:
            frac = (predicate.value - col.min_value) / value_range
            return max(0.0, min(1.0, frac))

        if predicate.op == Op.GT:
            frac = (col.max_value - predicate.value) / value_range
            return max(0.0, min(1.0, frac))

        if predicate.op == Op.GE:
            frac = (col.max_value - predicate.value) / value_range
            return max(0.0, min(1.0, frac))

        if predicate.op == Op.BETWEEN:
            low, high = predicate.value
            frac = (high - low) / value_range
            return max(0.0, min(1.0, frac))

        return 0.5  # fallback

    @staticmethod
    def estimate_join_cost(plan: JoinPlan) -> float:
        """Estimate I/O cost for a join plan.

        Nested Loop:  left_pages + left_rows * right_pages
            (for each row in left, we scan all of right)

        Hash Join:  left_pages + right_pages
            (read both sides once; build hash table in memory)
            Plus a small overhead factor of 1.5 for hash table ops.

        Sort-Merge:  left_sort + right_sort + left_pages + right_pages
            where sort cost = pages * log2(pages) for external sort
        """
        left_table = plan.left.table
        right_table = plan.right.table

        left_pages = float(left_table.num_pages)
        right_pages = float(right_table.num_pages)

        if isinstance(plan, NestedLoopJoinPlan):
            return left_pages + left_table.num_rows * right_pages

        if isinstance(plan, HashJoinPlan):
            # Read both sides + 50% overhead for hashing
            return (left_pages + right_pages) * 1.5

        if isinstance(plan, SortMergeJoinPlan):
            left_sort = left_pages * max(1.0, math.log2(max(1, left_pages)))
            right_sort = right_pages * max(1.0, math.log2(max(1, right_pages)))
            return left_sort + right_sort + left_pages + right_pages

        return float("inf")


# ── Query Planner ──

@dataclass
class Query:
    """A simplified query representation.

    Supports single-table SELECT with predicates and two-table JOINs.
    """
    tables: list[Table]
    predicates: list[Predicate] = field(default_factory=list)
    join_column: str | None = None
    indexes: list[str] = field(default_factory=list)  # column names with indexes


class QueryPlanner:
    """Cost-based query planner.

    Given a Query, the planner enumerates candidate plans, estimates the
    cost of each, and returns the plan with the lowest cost.
    """

    def __init__(self) -> None:
        self.estimator = CostEstimator()

    def plan_select(
        self,
        table: Table,
        predicates: list[Predicate],
        indexes: list[str] | None = None,
    ) -> FullScanPlan | IndexScanPlan:
        """Choose between full scan and index scan for a single table.

        If an index exists on a predicate column and the selectivity is
        low enough that the index scan is cheaper, use the index.
        """
        indexes = indexes or []

        # Baseline: full scan
        full_scan = FullScanPlan(table=table)
        full_scan.cost = self.estimator.estimate_scan_cost(table)
        best_plan: FullScanPlan | IndexScanPlan = full_scan

        # Try index scans for each predicate that has an index
        for pred in predicates:
            if pred.column in indexes:
                sel = self.estimator.selectivity(pred, table)
                idx_plan = IndexScanPlan(
                    table=table,
                    index_column=pred.column,
                    predicate=pred,
                )
                idx_plan.cost = self.estimator.estimate_index_cost(table, sel)
                if idx_plan.cost < best_plan.cost:
                    best_plan = idx_plan

        return best_plan

    def plan_join(
        self,
        left_table: Table,
        right_table: Table,
        join_column: str,
        method: str | None = None,
    ) -> JoinPlan:
        """Choose the best join strategy between two tables.

        If method is specified ("nested_loop", "hash", "sort_merge"),
        use that. Otherwise, enumerate all three and pick the cheapest.
        """
        left_scan = FullScanPlan(table=left_table)
        left_scan.cost = self.estimator.estimate_scan_cost(left_table)
        right_scan = FullScanPlan(table=right_table)
        right_scan.cost = self.estimator.estimate_scan_cost(right_table)

        candidates: list[JoinPlan] = []

        if method is None or method == "nested_loop":
            nl = NestedLoopJoinPlan(left=left_scan, right=right_scan, join_column=join_column)
            nl.cost = self.estimator.estimate_join_cost(nl)
            candidates.append(nl)

        if method is None or method == "hash":
            hj = HashJoinPlan(left=left_scan, right=right_scan, join_column=join_column)
            hj.cost = self.estimator.estimate_join_cost(hj)
            candidates.append(hj)

        if method is None or method == "sort_merge":
            sm = SortMergeJoinPlan(left=left_scan, right=right_scan, join_column=join_column)
            sm.cost = self.estimator.estimate_join_cost(sm)
            candidates.append(sm)

        # Pick lowest cost
        candidates.sort(key=lambda p: p.cost)
        return candidates[0]

    def optimize(self, query: Query) -> PlanNode:
        """Optimize a Query: try all candidate plans, pick the cheapest.

        For single-table queries: choose scan vs index.
        For two-table queries: choose scan/index for each side, then
        choose the join algorithm.
        """
        if len(query.tables) == 1:
            return self.plan_select(
                query.tables[0],
                query.predicates,
                query.indexes,
            )

        if len(query.tables) == 2 and query.join_column:
            left_table = query.tables[0]
            right_table = query.tables[1]

            # Plan access for each side
            left_plan = self.plan_select(
                left_table,
                [p for p in query.predicates if left_table.get_column(p.column)],
                query.indexes,
            )
            right_plan = self.plan_select(
                right_table,
                [p for p in query.predicates if right_table.get_column(p.column)],
                query.indexes,
            )

            # Try all join strategies
            candidates: list[JoinPlan] = []
            for JoinClass in (NestedLoopJoinPlan, HashJoinPlan, SortMergeJoinPlan):
                plan = JoinClass(
                    left=left_plan,
                    right=right_plan,
                    join_column=query.join_column,
                )
                plan.cost = self.estimator.estimate_join_cost(plan)
                candidates.append(plan)

            candidates.sort(key=lambda p: p.cost)
            return candidates[0]

        # Fallback: full scan of first table
        plan = FullScanPlan(table=query.tables[0])
        plan.cost = self.estimator.estimate_scan_cost(query.tables[0])
        return plan
