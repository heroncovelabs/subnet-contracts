"""Deterministic tests for the Yubot issue label and complexity filter."""
import copy
import unittest

from subnet_contracts.yubot_issue_label_filter import (
    classify_issue,
    issue_complexity,
    normalize_labels,
    select_graded_candidates,
)


def issue(number, labels=("graded",), **kw):
    d = {"number": number, "labels": list(labels)}
    d.update(kw)
    return d


def reason(i):
    return classify_issue(i)["reason"]


class FilterTests(unittest.TestCase):
    def test_normalize_labels(self):
        self.assertEqual(normalize_labels([" Graded ", {"name": "B"}, "b", ""]), ["b", "graded"])
        self.assertEqual(normalize_labels(None), [])
        with self.assertRaises(TypeError):
            normalize_labels("graded")
        with self.assertRaises(TypeError):
            normalize_labels([1])

    def test_complexity_sources(self):
        self.assertEqual(issue_complexity(issue(1, complexity=3)), 3)
        self.assertEqual(issue_complexity(issue(1, ["Complexity:4"])), 4)
        self.assertIsNone(issue_complexity(issue(1)))
        self.assertIsNone(issue_complexity(issue(1, complexity=11)))
        self.assertIsNone(issue_complexity(issue(1, ["complexity:x"])))
        with self.assertRaises(TypeError):
            issue_complexity(issue(1, complexity=True))

    def test_reasons(self):
        self.assertEqual(reason(issue(1, complexity=2)), "eligible")
        self.assertEqual(reason(issue(1, complexity=2, repo_visibility="private")),
                         "not_public_repo")
        self.assertEqual(reason(issue(1, complexity=2, state="closed")), "not_open")
        self.assertEqual(reason(issue(1, ["graded", "Manual-Only"], complexity=2)), "manual_only")
        self.assertEqual(reason(issue(1, ["bug"], complexity=2)), "not_graded")
        self.assertEqual(reason(issue(1)), "missing_complexity")

    def test_range(self):
        r = select_graded_candidates([issue(1, complexity=1), issue(2, complexity=5)],
                                     min_complexity=2, max_complexity=6)
        self.assertEqual(r["selected"], [2])
        self.assertEqual(r["skipped"], [{"number": 1, "reason": "complexity_out_of_range"}])

    def test_selection_order_and_limit(self):
        issues = [issue(5, complexity=3), issue(2, complexity=3), issue(9, complexity=1),
                  issue(7, ["manual-only", "graded"], complexity=1),
                  issue(8, complexity=2, repo_visibility="private")]
        r = select_graded_candidates(issues, limit=2)
        self.assertEqual(r["selected"], [9, 2])
        self.assertEqual(r["skipped"], [{"number": 7, "reason": "manual_only"},
                                        {"number": 8, "reason": "not_public_repo"},
                                        {"number": 5, "reason": "over_limit"}])

    def test_zero_limit_and_duplicates(self):
        self.assertEqual(select_graded_candidates([issue(1, complexity=1)], limit=0)["selected"], [])
        r = select_graded_candidates([issue(1, complexity=1), issue(1, complexity=2)])
        self.assertEqual(r["selected"], [1])
        self.assertEqual(r["skipped"], [{"number": 1, "reason": "duplicate"}])

    def test_no_mutation_and_determinism(self):
        issues = [issue(3, ["Graded"], complexity=2), issue(1, ["complexity:1", "graded"])]
        before = copy.deepcopy(issues)
        a = select_graded_candidates(issues)
        self.assertEqual(a, select_graded_candidates(iter(issues)))
        self.assertEqual(issues, before)
        self.assertEqual(a["selected"], [1, 3])

    def test_validation(self):
        for bad in (-1, 101):
            with self.assertRaises(ValueError):
                select_graded_candidates([], limit=bad)
        with self.assertRaises(TypeError):
            select_graded_candidates([], limit=True)
        with self.assertRaises(ValueError):
            select_graded_candidates([], min_complexity=5, max_complexity=2)
        with self.assertRaises(TypeError):
            select_graded_candidates("abc")
        with self.assertRaises(TypeError):
            select_graded_candidates([5])
        with self.assertRaises(ValueError):
            select_graded_candidates([issue(0, complexity=1)])
        with self.assertRaises(TypeError):
            select_graded_candidates([{"labels": []}])


if __name__ == "__main__":
    unittest.main()
