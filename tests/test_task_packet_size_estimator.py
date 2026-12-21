"""Deterministic tests for the task packet size estimator."""

import unittest

from subnet_contracts.task_packet_size_estimator import (
    PER_FILE_OVERHEAD_BYTES,
    estimate_packet,
    estimate_payload_bytes,
)


def _b64(raw):
    return -(-raw // 3) * 4


class EstimatePayloadTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(estimate_payload_bytes({}), 0)

    def test_text_bytes_and_int(self):
        files = {"a": "h\u00e9llo", "b": b"123", "c": 10}
        raw = 6 + 3 + 10 + 3 * (1 + PER_FILE_OVERHEAD_BYTES)
        self.assertEqual(estimate_payload_bytes(files), _b64(raw))

    def test_path_length_counts_utf8(self):
        raw = len("\u00e9".encode()) + PER_FILE_OVERHEAD_BYTES
        self.assertEqual(estimate_payload_bytes({"\u00e9": 0}), _b64(raw))

    def test_deterministic(self):
        f = {"x": "abc", "y": b"d"}
        self.assertEqual(estimate_payload_bytes(f), estimate_payload_bytes(dict(f)))

    def test_invalid_inputs(self):
        for bad in ([("a", 1)], None):
            with self.assertRaises(TypeError):
                estimate_payload_bytes(bad)
        with self.assertRaises(ValueError):
            estimate_payload_bytes({"a": -1})
        with self.assertRaises(ValueError):
            estimate_payload_bytes({"": 1})
        with self.assertRaises(TypeError):
            estimate_payload_bytes({"a": 1.5})
        with self.assertRaises(TypeError):
            estimate_payload_bytes({"a": True})
        with self.assertRaises(ValueError):
            estimate_payload_bytes({1: 1})


class EstimatePacketTests(unittest.TestCase):
    def test_ok(self):
        r = estimate_packet({"a.py": "x"})
        self.assertEqual(r["status"], "ok")
        self.assertEqual(r["warnings"], [])
        self.assertEqual(r["file_count"], 1)

    def test_file_count_warn_and_exceeded(self):
        files = {f"f{i}": 0 for i in range(8)}
        r = estimate_packet(files, max_files=10)
        self.assertEqual(r["status"], "warn")
        self.assertEqual(len(r["warnings"]), 1)
        self.assertIn("file count", r["warnings"][0])
        files["f8"] = 0
        files["f9"] = 0
        self.assertEqual(estimate_packet(files, max_files=10)["status"], "warn")
        files["f10"] = 0
        r = estimate_packet(files, max_files=10)
        self.assertEqual(r["status"], "exceeded")
        self.assertIn("exceeds", r["warnings"][0])

    def test_payload_boundaries(self):
        files = {"a": 0}
        size = estimate_payload_bytes(files)
        self.assertEqual(estimate_packet(files, max_payload_bytes=size)["status"], "warn")
        self.assertEqual(
            estimate_packet(files, max_payload_bytes=size - 1)["status"], "exceeded"
        )
        self.assertEqual(
            estimate_packet(files, max_payload_bytes=size * 10)["status"], "ok"
        )

    def test_both_limits_exceeded(self):
        r = estimate_packet({"a": 1000, "b": 1000}, max_payload_bytes=100, max_files=1)
        self.assertEqual(r["status"], "exceeded")
        self.assertEqual(len(r["warnings"]), 2)

    def test_exceeded_not_downgraded_by_later_warn(self):
        r = estimate_packet({"a": 5000, "b": 0}, max_payload_bytes=100, max_files=2)
        self.assertEqual(r["status"], "exceeded")
        self.assertEqual(len(r["warnings"]), 2)

    def test_ratios(self):
        r = estimate_packet({"a": 0}, max_payload_bytes=1000, max_files=4)
        self.assertEqual(r["file_ratio"], 0.25)
        self.assertEqual(r["payload_ratio"], r["estimated_payload_bytes"] / 1000)

    def test_invalid_limits(self):
        for kw in (
            {"max_files": 0},
            {"max_files": True},
            {"max_payload_bytes": -1},
            {"max_payload_bytes": 1.5},
            {"warn_ratio": 0},
            {"warn_ratio": 1.5},
        ):
            with self.assertRaises(ValueError, msg=str(kw)):
                estimate_packet({}, **kw)
        with self.assertRaises(TypeError):
            estimate_packet({}, warn_ratio="x")
        with self.assertRaises(TypeError):
            estimate_packet({}, warn_ratio=True)


if __name__ == "__main__":
    unittest.main()
