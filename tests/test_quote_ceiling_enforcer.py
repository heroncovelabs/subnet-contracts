"""Deterministic tests for the Graded quote ceiling enforcer."""
import unittest
from decimal import Decimal

from subnet_contracts.quote_ceiling_enforcer import (
    ACCEPT,
    REJECT,
    SPLIT,
    enforce_quote_ceiling,
)


def quote(total, items=None, quote_id="q1"):
    q = {"quote_id": quote_id, "total": total}
    if items is not None:
        q["line_items"] = [{"item_id": i, "amount": a} for i, a in items]
    return q


class QuoteCeilingTests(unittest.TestCase):
    def test_accept_under_cap(self):
        d = enforce_quote_ceiling(quote("5.00"), "10")
        self.assertEqual(d.decision, ACCEPT)
        self.assertEqual(d.overage, 0)
        self.assertEqual(d.accepted_total, Decimal("5.00"))

    def test_accept_exactly_at_cap(self):
        self.assertEqual(enforce_quote_ceiling(quote(10), 10).decision, ACCEPT)

    def test_accept_lists_items(self):
        d = enforce_quote_ceiling(quote(3, [("a", 1), ("b", 2)]), 5)
        self.assertEqual(d.accepted_items, ("a", "b"))

    def test_reject_without_items(self):
        d = enforce_quote_ceiling(quote(11), 10)
        self.assertEqual(d.decision, REJECT)
        self.assertEqual(d.overage, 1)
        self.assertEqual(d.deferred_total, 11)

    def test_reject_when_no_item_fits(self):
        d = enforce_quote_ceiling(quote(30, [("a", 15), ("b", 15)]), 10)
        self.assertEqual(d.decision, REJECT)
        self.assertEqual(d.deferred_items, ("a", "b"))

    def test_split_partial(self):
        d = enforce_quote_ceiling(quote(14, [("a", 6), ("b", 5), ("c", 3)]), 10)
        self.assertEqual(d.decision, SPLIT)
        self.assertEqual(d.accepted_items, ("a", "c"))
        self.assertEqual(d.deferred_items, ("b",))
        self.assertEqual(d.accepted_total, 9)
        self.assertEqual(d.deferred_total, 5)
        self.assertEqual(d.overage, 4)

    def test_zero_cap_rejects(self):
        d = enforce_quote_ceiling(quote(4, [("a", 4)]), 0)
        self.assertEqual(d.decision, REJECT)

    def test_zero_amount_item_not_counted_as_fit(self):
        d = enforce_quote_ceiling(quote(20, [("free", 0), ("a", 20)]), 5)
        self.assertEqual(d.decision, REJECT)

    def test_to_dict_is_deterministic(self):
        q = quote(14, [("a", 6), ("b", 8)])
        d = enforce_quote_ceiling(q, 10)
        self.assertEqual(d.to_dict(), enforce_quote_ceiling(q, 10).to_dict())
        self.assertEqual(d.to_dict()["decision"], "split")
        self.assertEqual(d.to_dict()["cap"], "10")

    def test_inputs_not_mutated(self):
        q = quote(14, [("a", 6), ("b", 8)])
        before = repr(q)
        enforce_quote_ceiling(q, 10)
        self.assertEqual(repr(q), before)

    def test_invalid_inputs(self):
        bad = [
            (quote(1.5), 10, TypeError),
            (quote(True), 10, TypeError),
            (quote(5), -1, ValueError),
            (quote(5), "abc", ValueError),
            (quote(5), 1.0, TypeError),
            (quote("-5"), 10, ValueError),
            (quote("NaN"), 10, ValueError),
            (quote(5, quote_id=""), 10, ValueError),
            ([], 10, TypeError),
            (quote(3, [("a", 1), ("b", 1)]), 10, ValueError),
            (quote(2, [("a", 1), ("a", 1)]), 10, ValueError),
            ({"quote_id": "q", "total": 1, "line_items": "ab"}, 10, TypeError),
            ({"quote_id": "q", "total": 1, "line_items": [1]}, 10, TypeError),
        ]
        for q, cap, exc in bad:
            with self.subTest(q=q, cap=cap):
                with self.assertRaises(exc):
                    enforce_quote_ceiling(q, cap)


if __name__ == "__main__":
    unittest.main()
