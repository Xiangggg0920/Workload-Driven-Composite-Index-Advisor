"""Storage-budgeted index selection with workload overlap accounting."""
from __future__ import annotations
from dataclasses import dataclass
from .cost_model import ScoredCandidate

EXACT_SCORE_TOLERANCE = 0.01
JOIN_ONLY_BENEFIT_FACTOR = 0.75


@dataclass(frozen=True)
class Selection:
    selected: tuple[ScoredCandidate, ...]
    budget_bytes: int
    estimated_benefit: float
    exact: bool
    join_adjusted_benefit: float | None = None

    @property
    def used_bytes(self) -> int:
        return sum(item.estimated_bytes for item in self.selected)


def _gain(item: ScoredCandidate, coverage: tuple[float, ...]) -> float:
    return sum(max(0.0, x - old) for x, old in zip(item.savings_by_query, coverage))


def select_indexes(items: list[ScoredCandidate], budget_bytes: int,
                   exact_limit: int = 16) -> Selection:
    """Select indexes by estimated workload benefit within the byte budget.

    Exhaustive search re-ranks near-optimal subsets after discounting join-only
    benefits. Larger candidate sets use the original marginal-benefit greedy
    search. Both take at most one index's benefit per query and table.
    """
    if budget_bytes < 0:
        raise ValueError("budget_bytes must not be negative")
    feasible = sorted((x for x in items if x.estimated_bytes <= budget_bytes and x.independent_benefit > 0),
                      key=lambda c: c.index.label)
    if not feasible:
        return Selection((), budget_bytes, 0.0, True)
    nqueries = len(feasible[0].savings_by_query)
    if any(len(x.savings_by_query) != nqueries for x in feasible):
        raise ValueError("candidate score vectors must be aligned")
    zero = tuple(0.0 for _ in range(nqueries))

    if len(feasible) <= exact_limit:
        def subsets(pos, selected, used, covered):
            if pos == len(feasible):
                yield sum(covered), used, selected
                return
            item = feasible[pos]
            yield from subsets(pos + 1, selected, used, covered)
            if used + item.estimated_bytes <= budget_bytes:
                next_covered = tuple(max(a, b) for a, b in zip(covered, item.savings_by_query))
                yield from subsets(pos + 1, selected + (item,), used + item.estimated_bytes, next_covered)

        best_score, _, best = max(subsets(0, (), 0, zero), key=lambda x: (x[0], -x[1]))
        if not any(item.join_only_dimensions for item in feasible):
            return Selection(best, budget_bytes, best_score, True)

        adjusted = {}
        for item in feasible:
            savings = list(item.savings_by_query)
            for dimension in item.join_only_dimensions:
                savings[dimension] *= JOIN_ONLY_BENEFIT_FACTOR
            adjusted[item] = tuple(savings)

        def adjusted_score(selected):
            return sum(map(max, zip(*(adjusted[item] for item in selected))))

        minimum_score = best_score * (1 - EXACT_SCORE_TOLERANCE)
        contenders = (
            (adjusted_score(selected), score, -used, selected)
            for score, used, selected in subsets(0, (), 0, zero)
            if score >= minimum_score
        )
        reranked_score, original_score, _, best = max(contenders, key=lambda x: x[:3])
        return Selection(best, budget_bytes, original_score, True, reranked_score)

    # For larger candidate sets, use a bounded, reproducible heuristic.
    chosen: list[ScoredCandidate] = []
    unused = feasible[:]
    covered = zero
    remaining = budget_bytes
    while True:
        choices = [( _gain(x, covered) / x.estimated_bytes, _gain(x, covered), x)
                   for x in unused if x.estimated_bytes <= remaining]
        if not choices:
            break
        choices.sort(key=lambda part: (-part[0], -part[1], part[2].index.label))
        _, improvement, pick = choices[0]
        if improvement <= 1e-9:
            break
        chosen.append(pick)
        unused.remove(pick)
        remaining -= pick.estimated_bytes
        covered = tuple(max(a, b) for a, b in zip(covered, pick.savings_by_query))
    return Selection(tuple(chosen), budget_bytes, sum(covered), False)
