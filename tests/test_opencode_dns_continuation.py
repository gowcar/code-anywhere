import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("dns_continuation", Path(__file__).parents[1] / "scripts/opencode-complete-dns.py")
continuation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(continuation)


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.result = {"ticket": {"name": "SWP-13011341", "applicant_user": "owner@example.test", "form_data": {
            "old_record": [], "change_routing_policy": False, "record_sets": [{
                "domain": continuation.DOMAIN, "value": continuation.TARGET, "entry_type": "CNAME",
                "dns_type": "public", "action": "create", "domain_id": 2903170, "env": "live"}]}},
            "tracking": {"current_phases": ["SRE Approval"]},
            "actions": [{"target": "Approve", "from_phase": "SRE Approval"}]}

    def test_only_own_authorized_stages_can_advance(self):
        self.assertEqual(continuation.own_approval(self.result, "owner@example.test"), "SRE Approval")
        self.result["actions"][0]["from_phase"] = "Applicant Approval"
        self.result["tracking"]["current_phases"] = ["Applicant Approval"]
        self.assertEqual(continuation.own_approval(self.result, "owner@example.test"), "Applicant Approval")

    def test_security_stage_never_advances_even_if_an_action_is_exposed(self):
        self.result["actions"][0]["from_phase"] = "Security Approval"
        self.assertIsNone(continuation.own_approval(self.result, "owner@example.test"))
        self.result["actions"][0]["from_phase"] = "SRE Approval"
        self.result["tracking"]["current_phases"] = ["Security Approval", "SRE Approval"]
        self.assertIsNone(continuation.own_approval(self.result, "owner@example.test"))

    def test_changed_record_or_foreign_identity_stops_automation(self):
        with self.assertRaises(ValueError):
            continuation.own_approval(self.result, "other@example.test")
        self.result["ticket"]["form_data"]["record_sets"][0]["value"] = "foreign.example.test"
        with self.assertRaises(ValueError):
            continuation.own_approval(self.result, "owner@example.test")

    def test_extra_record_cannot_be_included_in_the_approval(self):
        self.result["ticket"]["form_data"]["record_sets"].append(copy.deepcopy(self.result["ticket"]["form_data"]["record_sets"][0]))
        with self.assertRaises(ValueError):
            continuation.own_approval(self.result, "owner@example.test")
