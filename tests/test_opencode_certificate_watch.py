import importlib.util
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("certificate_watch", Path(__file__).parents[1] / "scripts/opencode-watch-certificate.py")
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)


class CertificateWatchTests(unittest.TestCase):
    def test_timer_entrypoint_persists_private_report_and_does_not_send_healthy_alert(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "certificate.json"
            current = {"status": "healthy", "checked_at": 100000, "days_left": 27, "tls_verified": True}
            with patch.object(watch.sys, "argv", ["watch", "--hostname", "private.example",
                                                  "--certificate-manager", "alb", "--report", str(report), "--notify"]), \
                    patch.object(watch, "probe", return_value=current), \
                    patch.object(watch, "notify") as notify, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(watch.main(), 0)
            self.assertEqual(json.loads(report.read_text())["status"], "healthy")
            self.assertEqual(report.stat().st_mode & 0o777, 0o600)
            notify.assert_not_called()

    def test_served_expiry_is_classified_at_each_action_boundary(self):
        now = 1_800_000_000
        for days, status in [(15, "healthy"), (14, "warning"), (7, "urgent"), (3, "critical"),
                             (0, "expired"), (-1, "expired")]:
            with self.subTest(days=days):
                self.assertEqual(watch.expiry_status(now + days * 86400, now), status)

    def test_healthy_first_check_is_silent_and_recovery_notifies_once(self):
        current = {"status": "healthy", "checked_at": 200000}
        self.assertFalse(watch.should_notify(current, {}))
        self.assertTrue(watch.should_notify(current, {"last_notified_status": "warning"}))
        self.assertFalse(watch.should_notify(current, {"last_notified_status": "healthy"}))

    def test_escalation_notifies_immediately_and_same_level_reminds_daily(self):
        previous = {"last_notified_status": "warning", "last_notified_at": 100000}
        self.assertTrue(watch.should_notify({"status": "urgent", "checked_at": 100001}, previous))
        self.assertFalse(watch.should_notify({"status": "warning", "checked_at": 100001}, previous))
        self.assertTrue(watch.should_notify({"status": "warning", "checked_at": 186400}, previous))

    def test_failed_probe_alert_does_not_claim_a_valid_or_renewed_certificate(self):
        current = {"status": "probe_failed", "hostname": "private.example", "checked_at": 100000,
                   "error_type": "SSLCertVerificationError"}
        self.assertTrue(watch.should_notify(current, {}))
        self.assertIn("证书检查失败", watch.message(current))
        self.assertNotIn("已恢复", watch.message(current))

    def test_dns_failure_is_not_reported_as_certificate_failure(self):
        text = watch.message({"status": "probe_failed", "hostname": "private.example", "error_type": "gaierror"})
        self.assertIn("域名解析失败", text)
        self.assertIn("未能检查证书", text)
        self.assertNotIn("证书检查失败", text)

    def test_expiry_instructions_match_certificate_owner(self):
        current = {"status": "warning", "hostname": "private.example", "expires_at": 1800000000,
                   "days_left": 10, "certificate_manager": "alb"}
        self.assertIn("ALB", watch.message(current))
        self.assertNotIn("OpenResty", watch.message(current))
        current["certificate_manager"] = "local"
        self.assertIn("OpenResty", watch.message(current))

    def test_changing_target_does_not_emit_false_recovery_or_reuse_alert_receipt(self):
        for changed in [{"hostname": "old.example"}, {"port": 8443}, {"certificate_manager": "local"}]:
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as directory:
                report = Path(directory) / "certificate.json"
                previous = {"hostname": "private.example", "port": 443, "certificate_manager": "alb",
                            "last_notified_status": "probe_failed", "last_notified_at": 100000, **changed}
                report.write_text(json.dumps(previous))
                with patch.object(watch.sys, "argv", ["watch", "--hostname", "private.example",
                                                      "--certificate-manager", "alb", "--report", str(report), "--notify"]), \
                        patch.object(watch, "probe", return_value={"status": "healthy", "checked_at": 200000}), \
                        patch.object(watch, "notify") as notify, contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(watch.main(), 0)
                notify.assert_not_called()
                self.assertNotIn("last_notified_status", json.loads(report.read_text()))
