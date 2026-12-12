import unittest
from advisor.candidates import IndexCandidate
from advisor.cost_model import ScoredCandidate, score_candidate
from advisor.optimizer import select_indexes
from advisor.parser import parse_workload
from advisor.statistics import ColumnStats, TableStats


def make(name, size, scores, join_only_dimensions=()):
    return ScoredCandidate(IndexCandidate('tpch', 'orders', (name, 'o_orderdate')),
                           size, tuple(scores), join_only_dimensions)


class OptimizerTests(unittest.TestCase):
    def test_budget_is_hard_limit(self):
        a, b = make('a', 10, [10]), make('b', 15, [11])
        s = select_indexes([a,b], 15)
        self.assertLessEqual(s.used_bytes, 15)
        self.assertEqual(s.selected, (b,))

    def test_overlap_not_double_counted(self):
        a, b = make('a', 10, [20, 0]), make('b', 10, [20, 0])
        s = select_indexes([a,b], 20)
        self.assertEqual(len(s.selected), 1)
        self.assertEqual(s.estimated_benefit, 20)

    def test_complementary_indexes(self):
        a, b = make('a', 10, [20, 0]), make('b', 10, [0, 20])
        s = select_indexes([a,b], 20)
        self.assertEqual(len(s.selected), 2)
        self.assertEqual(s.estimated_benefit, 40)

    def test_zero_budget(self):
        s = select_indexes([make('a', 10, [20])], 0)
        self.assertEqual(s.estimated_benefit, 0)
        self.assertEqual(s.selected, ())

    def test_greedy_fallback(self):
        items = [make(f'x{i}', 10, [i+1]) for i in range(18)]
        s = select_indexes(items, 10)
        self.assertFalse(s.exact)
        self.assertEqual(s.estimated_benefit, 18)
        self.assertEqual(s.used_bytes, 10)

    def test_exact_reranking_includes_one_percent_boundary_and_excludes_lower_scores(self):
        join = make('join', 10, [100, 0], (0,))
        boundary = make('near', 10, [99, 0])
        outside = make('outside', 10, [98, 0])
        self.assertEqual(select_indexes([join, outside], 10).selected, (join,))
        selection = select_indexes([join, boundary, outside], 10)
        self.assertEqual(selection.selected, (boundary,))
        self.assertEqual(selection.estimated_benefit, 99)
        self.assertEqual(selection.join_adjusted_benefit, 99)
        greedy = select_indexes([join, boundary, outside], 10, exact_limit=2)
        self.assertEqual(greedy.selected, (join,))
        self.assertIsNone(greedy.join_adjusted_benefit)

    def test_reranking_discounts_before_taking_best_benefit_per_dimension(self):
        join = make('join', 10, [100, 10], (0,))
        local = make('local', 10, [85, 0])
        selection = select_indexes([join, local], 20)
        self.assertEqual(selection.selected, (join, local))
        self.assertEqual(selection.estimated_benefit, 110)
        self.assertEqual(selection.join_adjusted_benefit, 95)

    def test_cost_model_marks_only_the_join_only_prefix(self):
        cols = {"orderkey": ColumnStats(100, 0, 4), "status": ColumnStats(3, 0, 2)}
        tables = {name: TableStats("tpch", name, 100, 819200, cols)
                  for name in ("orders", "lineitem")}
        parsed = parse_workload(
            "SELECT o.orderkey FROM tpch.orders o JOIN tpch.lineitem l ON o.orderkey=l.orderkey;"
            "SELECT o.orderkey FROM tpch.orders o JOIN tpch.lineitem l ON o.orderkey=l.orderkey "
            "WHERE o.status='F';")
        index = IndexCandidate("tpch", "orders", ("orderkey", "status"))
        scores = score_candidate(index, parsed.queries, tables)
        self.assertEqual(scores.join_only_dimensions, (1,))
        self.assertGreater(scores.savings_by_query[3], 0)


if __name__ == '__main__':
    unittest.main()
