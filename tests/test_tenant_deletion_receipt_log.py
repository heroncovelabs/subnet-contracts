"""Deterministic tests for the tenant deletion receipt log."""
import unittest

from subnet_contracts.tenant_deletion_receipt_log import (
    CHECKPOINTS, GENESIS_HASH, ReceiptLogError, TenantDeletionReceiptLog)

EV = "a" * 64
T = "2026-01-01T00:00:00Z"


def full_log(tenant="t1"):
    log = TenantDeletionReceiptLog()
    for c in CHECKPOINTS:
        log.append(tenant, c, "deleted", T, EV)
    return log


class ReceiptLogTests(unittest.TestCase):
    def test_empty_log(self):
        log = TenantDeletionReceiptLog()
        self.assertEqual(log.head_hash, GENESIS_HASH)
        self.assertTrue(log.verify_chain())
        st = log.offboarding_status("t1")
        self.assertFalse(st["complete"])
        self.assertEqual(st["outstanding"], list(CHECKPOINTS))

    def test_complete(self):
        st = full_log().mark_offboarding_complete("t1")
        self.assertTrue(st["complete"])
        self.assertEqual(st["outstanding"], [])

    def test_partial_incomplete(self):
        log = TenantDeletionReceiptLog()
        log.append("t1", "cache", "deleted", T, EV)
        log.append("t1", "blob", "pending", T)
        st = log.offboarding_status("t1")
        self.assertEqual(st["checkpoints"]["cache"], "deleted")
        self.assertEqual(st["checkpoints"]["blob"], "pending")
        self.assertEqual(st["checkpoints"]["branch"], "missing")
        with self.assertRaises(ReceiptLogError):
            log.mark_offboarding_complete("t1")

    def test_latest_receipt_wins(self):
        log = full_log()
        log.append("t1", "branch", "failed", T)
        self.assertFalse(log.offboarding_status("t1")["complete"])
        log.append("t1", "branch", "deleted", T, EV)
        self.assertTrue(log.offboarding_status("t1")["complete"])

    def test_tenants_isolated(self):
        log = full_log("t1")
        self.assertFalse(log.offboarding_status("t2")["complete"])

    def test_validation(self):
        log = TenantDeletionReceiptLog()
        bad = [("", "cache", "deleted", T, EV), ("t", "nope", "deleted", T, EV),
               ("t", "cache", "gone", T, EV), ("t", "cache", "deleted", "", EV),
               ("t", "cache", "deleted", T, ""), ("t", "cache", "deleted", T, "XYZ"),
               (None, "cache", "pending", T, "")]
        for args in bad:
            with self.assertRaises(ReceiptLogError, msg=str(args)):
                log.append(*args)
        self.assertEqual(len(log), 0)

    def test_chain_links_and_determinism(self):
        a, b = full_log(), full_log()
        self.assertEqual(a.entries(), b.entries())
        es = a.entries()
        self.assertEqual(es[0]["prev_hash"], GENESIS_HASH)
        for prev, cur in zip(es, es[1:]):
            self.assertEqual(cur["prev_hash"], prev["entry_hash"])
        self.assertEqual(a.head_hash, es[-1]["entry_hash"])

    def test_tamper_detected(self):
        es = full_log().entries()
        es[1]["status"] = "pending"
        with self.assertRaises(ReceiptLogError):
            TenantDeletionReceiptLog(es)

    def test_removed_and_reordered_detected(self):
        es = full_log().entries()
        with self.assertRaises(ReceiptLogError):
            TenantDeletionReceiptLog(es[:1] + es[2:])
        with self.assertRaises(ReceiptLogError):
            TenantDeletionReceiptLog([es[1], es[0]] + es[2:])

    def test_missing_field_detected(self):
        es = full_log().entries()
        del es[0]["entry_hash"]
        with self.assertRaises(ReceiptLogError):
            TenantDeletionReceiptLog(es)

    def test_roundtrip(self):
        log = full_log()
        again = TenantDeletionReceiptLog(log.entries())
        self.assertTrue(again.offboarding_status("t1")["complete"])
        self.assertEqual(again.head_hash, log.head_hash)

    def test_status_fails_after_internal_tamper(self):
        log = full_log()
        log._entries[0]["tenant_id"] = "other"
        with self.assertRaises(ReceiptLogError):
            log.offboarding_status("t1")

    def test_entries_returns_copies(self):
        log = full_log()
        log.entries()[0]["status"] = "failed"
        self.assertTrue(log.verify_chain())


if __name__ == "__main__":
    unittest.main()
