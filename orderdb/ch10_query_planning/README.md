# Chapter 10: Query Planning & Optimization

## The Scene

Wednesday, 3 PM. The analytics team runs a dashboard query joining the `users` table (100K rows) with the `orders` table (500K rows). It takes 47 seconds. A developer adds `WHERE user_id = 42`, expecting a sub-second response — but the query still takes 12 seconds. A full table scan is happening despite an index on `user_id`.

The culprit: the **query planner**. Every SQL database has one. It takes your declarative query ("what I want") and decides *how* to execute it ("which algorithm, which index, in what order"). Understanding the planner's reasoning is the difference between 12 seconds and 2 milliseconds.

---

## How Cost-Based Optimization Works

A cost-based optimizer follows three steps:

1. **Enumerate candidate plans** — For a given query, there are many possible execution strategies. Scan all rows? Use an index? Which join algorithm? Which order to join three tables?

2. **Estimate the cost of each plan** — The optimizer maintains statistics about each table (row count, distinct values, min/max per column) and uses them to estimate how many disk pages (I/O operations) each plan would read.

3. **Pick the cheapest** — The plan with the lowest estimated cost wins.

```
SQL Query
    |
    v
+------------------+
|  Parse & Rewrite |
+------------------+
    |
    v
+------------------+     +------------------+
|  Enumerate Plans | --> |  Estimate Costs  |
+------------------+     +------------------+
    |                           |
    v                           v
+------------------+     +------------------+
|  Compare Costs   | <-- |  Table Stats     |
+------------------+     +------------------+
    |
    v
  Best Plan --> Execute
```

---

## Selectivity Estimation

**Selectivity** is the fraction of rows a predicate matches (0.0 = no rows, 1.0 = all rows).

### Estimation rules:

| Predicate | Formula | Example |
|-----------|---------|---------|
| `col = value` | `1 / num_distinct` | `id = 42` on 100K distinct IDs → 0.001% |
| `col < value` | `(value - min) / (max - min)` | `age < 20` on [0, 100] → 20% |
| `col > value` | `(max - value) / (max - min)` | `age > 80` on [0, 100] → 20% |
| `col BETWEEN a AND b` | `(b - a) / (max - min)` | `age BETWEEN 25 AND 35` → 10% |

Low selectivity (few rows match) favors **index scans**. High selectivity (many rows match) favors **full scans**.

### The crossover point

```
Cost
  ^
  |  Full Scan ──────────────────────── (flat line)
  |
  |       Index Scan ────────/
  |                    ────/
  |              ────/
  |        ────/
  |  ────/
  +──────────────────────────────────> Selectivity
  0%    5%   10%        50%       100%
       ^
       |
   Crossover (~5-10%)
```

Below the crossover, index scan wins. Above it, the random I/O of jumping through B-tree leaves costs more than simply reading every page sequentially.

---

## Scan Strategies

### Full Scan (Sequential Scan)

Read every page of the table from disk, sequentially.

```
[Page 1] → [Page 2] → [Page 3] → ... → [Page N]
  ↓            ↓           ↓                ↓
 rows         rows        rows             rows
```

- **Cost**: `num_pages`
- **Best when**: most rows are needed, or no useful index exists
- **Benefit**: sequential I/O is fast on spinning disks and SSDs

### Index Scan (B-Tree Lookup)

Traverse the B-tree index to find matching row pointers, then fetch those rows.

```
         [Root]
        /      \
    [Node]    [Node]
    /    \    /    \
 [Leaf] [Leaf] [Leaf] [Leaf]
    |       |
    v       v
  Row 42  Row 99    (only fetch matching rows)
```

- **Cost**: `tree_depth + selectivity * num_pages`
- **Best when**: selectivity is low (< 5-10%)
- **Trade-off**: each row fetch is a random I/O; for many rows, this adds up

---

## Join Strategies

### Nested Loop Join — O(N * M)

```
For each row in LEFT:
    For each row in RIGHT:
        If LEFT.key == RIGHT.key:
            emit(LEFT, RIGHT)
```

- **Cost**: `left_pages + left_rows * right_pages`
- **Best when**: left table is tiny (< 100 rows), or an index exists on the right table's join column
- **Worst when**: both tables are large

### Hash Join — O(N + M)

```
Phase 1 (Build):
    For each row in SMALLER:
        hash(join_key) → insert into hash table

Phase 2 (Probe):
    For each row in LARGER:
        hash(join_key) → look up in hash table
        If match: emit(row, matched_row)
```

- **Cost**: `(left_pages + right_pages) * 1.5`
- **Best when**: equi-joins on large tables with enough RAM for the hash table
- **Worst when**: not enough memory to hold the hash table (spills to disk)

### Sort-Merge Join — O(N log N + M log M)

```
Phase 1: Sort LEFT by join_key
Phase 2: Sort RIGHT by join_key
Phase 3: Merge
    pointer_L → LEFT[0],  pointer_R → RIGHT[0]
    While both have rows:
        If L.key == R.key: emit match, advance both
        If L.key < R.key:  advance L
        If L.key > R.key:  advance R
```

- **Cost**: `left_sort + right_sort + left_pages + right_pages`
- **Best when**: data is already sorted (e.g., clustered index), or result needs ORDER BY
- **Worst when**: random order, small tables where hash join is simpler

### Comparison

```
Cost (pages)
  ^
  |
  |  NL Join ╱
  |         ╱
  |        ╱
  |       ╱
  |      ╱
  |     ╱  Sort-Merge ___________------
  |    ╱  ___------
  |   ╱--              Hash Join
  |  ═══════════════════════════════════
  +──────────────────────────────────────> Table Size
```

---

## Production Depth

### PostgreSQL: EXPLAIN ANALYZE

```sql
EXPLAIN ANALYZE
SELECT u.name, o.total
FROM users u JOIN orders o ON u.id = o.user_id
WHERE u.country = 'US';
```

PostgreSQL outputs a plan tree with:
- **Node types**: Seq Scan, Index Scan, Bitmap Heap Scan, Hash Join, Merge Join, Nested Loop
- **Estimated vs actual rows**: helps catch bad selectivity estimates
- **Buffers**: shared hit/read counts showing cache behavior
- PostgreSQL uses `pg_statistic` table with histograms and MCV (most common values) lists

### MySQL Optimizer

- Uses `EXPLAIN FORMAT=TREE` (8.0+) or `EXPLAIN FORMAT=JSON` for detailed plans
- The optimizer uses **index dive** sampling for IN-list cardinality
- `optimizer_switch` controls features: `index_merge`, `mrr`, `batched_key_access`
- Histograms added in MySQL 8.0 via `ANALYZE TABLE ... UPDATE HISTOGRAM`

### SQLite Query Planner

- Uses a simpler cost model with `SQLITE_STAT1` / `SQLITE_STAT4` tables
- **Next Generation Query Planner (NGQP)** since 3.8.0: enumerates join orders efficiently
- No hash join — uses nested loop with index lookups, or merge joins via sorting
- `EXPLAIN QUERY PLAN` shows the chosen strategy

### Common Patterns Across Databases

1. **Statistics go stale** — All databases need periodic `ANALYZE` / `VACUUM ANALYZE` to refresh stats. Stale stats lead to bad plans.
2. **Histograms beat uniform assumptions** — Equal-width or equal-depth histograms capture skew that simple min/max/distinct stats miss.
3. **Adaptive execution** — Some databases (Oracle, SQL Server) switch plans mid-execution if row estimates are wildly off.
4. **Plan caching** — Prepared statements cache plans. But a cached plan optimal for one parameter value may be terrible for another (parameter sniffing).

---

## Trade-offs

| Strategy | Best When | Worst When | Memory Needed |
|----------|-----------|------------|---------------|
| Full Scan | Low selectivity or no index | Highly selective query | Minimal |
| Index Scan | Highly selective query (< 5%) | Most rows match | Minimal |
| Nested Loop | Tiny left table or indexed right | Both tables large | Minimal |
| Hash Join | Equi-joins, enough RAM | Memory pressure | O(smaller table) |
| Sort-Merge | Pre-sorted data, range joins | Random order, small data | O(N log N) |

---

## Key Takeaways

1. **The planner is not magic** — it relies on statistics. Bad stats → bad plans.
2. **Selectivity drives everything** — a 0.001% selectivity makes index scan 1000x cheaper; 50% makes it worse than a full scan.
3. **Hash join is the default winner for large equi-joins** — unless memory is constrained.
4. **EXPLAIN is your best friend** — always check what the planner actually chose.
5. **Indexes help reads but hurt writes** — every INSERT/UPDATE must update every index.

---

## Running the Code

```bash
# Run the demo
python -m orderdb.ch10_query_planning

# Run tests
python -m pytest orderdb/ch10_query_planning/test_engine.py -v

# Open the visualizer
open orderdb/ch10_query_planning/visual.html
```
