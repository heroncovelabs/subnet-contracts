"""Deterministic tests for the Arbos channel status-card formatter."""

import copy
import unittest

from subnet_contracts.arbos_channel_summary_formatter import (
    MAX_CHECKS,
    MAX_RECEIPTS,
    format_status_card,
)

QUOTE = {"quote_id": "q-1", "status": "Graded", "repo_visibility": "public"}
CHECKS = [{"name": "unit tests", "outcome": "pass"}, {"name": "lint", "outcome": "FAILED"}]
RECEIPTS = [{"label": "Receipt 1", "url": "https://example.org/r/1"}]


class FormatStatusCardTests(unittest.TestCase):
    def test_full_card(self):
        out = format_status_card(QUOTE, CHECKS, RECEIPTS)
        self.assertEqual(
            out,
            "**Quote `q-1`** - Graded\n"
            "Source: public repo\n\n"
            "**Checks**\n- PASS: unit tests\n- FAIL: lint\n"
            "Totals: 1 pass, 1 fail, 0 skip, 0 pending\n\n"
            "**Receipts**\n- [Receipt 1](https://example.org/r/1)\n\n"
            "- The Ormas team\n",
        )

    def test_deterministic_and_no_mutation(self):
        args = (copy.deepcopy(QUOTE), copy.deepcopy(CHECKS), copy.deepcopy(RECEIPTS))
        before = copy.deepcopy(args)
        self.assertEqual(format_status_card(*args), format_status_card(*args))
        self.assertEqual(args, before)

    def test_private_repo_and_empty_sections(self):
        out = format_status_card(
            {"quote_id": "a", "status": "quoted", "repo_visibility": "Private"}
        )
        self.assertIn("private repo", out)
        self.assertIn("- none reported", out)
        self.assertIn("- none yet", out)
        self.assertNotIn("Totals", out)

    def test_visibility_optional(self):
        out = format_status_card({"quote_id": "a", "status": "running"})
        self.assertNotIn("Source:", out)

    def test_signature_last(self):
        self.assertTrue(format_status_card(QUOTE).endswith("- The Ormas team\n"))

    def test_extra_keys_ignored(self):
        q = dict(QUOTE, extra="hidden-value")
        c = [{"name": "x", "outcome": "skip", "note": "hidden-note"}]
        self.assertNotIn("hidden", format_status_card(q, c))

    def test_markdown_escaped(self):
        out = format_status_card(QUOTE, [{"name": "a*b [c](d)", "outcome": "pass"}])
        self.assertIn(r"a\*b \[c\]\(d\)", out)

    def test_whitespace_collapsed_and_truncated(self):
        out = format_status_card(QUOTE, [{"name": "a\n\n b", "outcome": "pass"}])
        self.assertIn("- PASS: a b\n", out)
        out = format_status_card(QUOTE, [{"name": "z" * 200, "outcome": "pass"}])
        self.assertIn("z" * 77, out)
        self.assertNotIn("z" * 78, out)

    def test_url_parentheses_encoded(self):
        out = format_status_card(QUOTE, None, [{"label": "r", "url": "https://e.org/a(b)"}])
        self.assertIn("(https://e.org/a%28b%29)", out)

    def test_check_overflow(self):
        checks = [{"name": f"c{i}", "outcome": "pass"} for i in range(MAX_CHECKS + 3)]
        out = format_status_card(QUOTE, checks)
        self.assertIn("- ...and 3 more", out)
        self.assertIn(f"Totals: {MAX_CHECKS + 3} pass", out)

    def test_receipt_overflow(self):
        rs = [{"label": f"r{i}", "url": "https://e.org/x"} for i in range(MAX_RECEIPTS + 2)]
        self.assertIn("- ...and 2 more", format_status_card(QUOTE, None, rs))

    def test_invalid_inputs(self):
        good = {"quote_id": "a", "status": "graded"}
        bad = [
            ([], None, None),
            ({"status": "graded"}, None, None),
            ({"quote_id": "a", "status": "weird"}, None, None),
            (dict(good, repo_visibility="x"), None, None),
            (good, "abc", None),
            (good, [{"name": "n", "outcome": "maybe"}], None),
            (good, [{"name": "", "outcome": "pass"}], None),
            (good, ["x"], None),
            (good, None, [{"label": "r", "url": "javascript:alert(1)"}]),
            (good, None, [{"label": "r", "url": "https://a b"}]),
            (good, None, [{"label": "", "url": "https://a.b"}]),
            (good, None, {"label": "r"}),
        ]
        for q, c, r in bad:
            with self.subTest(q=q, c=c, r=r):
                with self.assertRaises(ValueError):
                    format_status_card(q, c, r)

    def test_forbidden_terms_absent(self):
        out = format_status_card(QUOTE, CHECKS, RECEIPTS).lower()
        for term in ("margin", "reserve"):
            self.assertNotIn(term, out)


if __name__ == "__main__":
    unittest.main()
