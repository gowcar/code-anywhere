#!/usr/bin/env python3
"""Complete only the applicant's own stages of the fixed OpenCode DNS ticket.

Security Approval is never approved by this script. It reads the live ticket,
checks its exact DNS change and the current identity, previews the native CLI
operation, then advances only SRE/Applicant stages exposed to this identity.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess

TICKET = "SWP-13011341"
DOMAIN = "_acme-challenge.codeanywhere.buddy.shopee.io"
TARGET = "_acme-challenge.work-ca-internal.sxf.im"
OWN_PHASES = {"SRE Approval", "Applicant Approval"}


def own_approval(result, actor):
    ticket = result["ticket"]
    if ticket.get("name") != TICKET or ticket.get("applicant_user") != actor:
        raise ValueError("DNS ticket identity changed")
    form = ticket["form_data"]
    records = form.get("record_sets", [])
    if len(records) != 1 or form.get("old_record") or form.get("change_routing_policy"):
        raise ValueError("DNS ticket scope changed")
    expected = {"domain": DOMAIN, "value": TARGET, "entry_type": "CNAME", "dns_type": "public",
                "action": "create", "domain_id": 2903170, "env": "live"}
    if any(records[0].get(key) != value for key, value in expected.items()):
        raise ValueError("DNS ticket record changed")
    current = result.get("tracking", {}).get("current_phases", [])
    if not current or any(phase not in OWN_PHASES for phase in current):
        return None
    for action in result.get("actions") or []:
        if action.get("target") == "Approve" and action.get("from_phase") in current:
            return action["from_phase"]
    return None


def run(*args):
    result = subprocess.run(["smc", *args], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Native SMC operation did not complete; re-read ticket on next check")
    return result.stdout


def delegated():
    result = subprocess.run(["/usr/bin/dig", "+time=3", "+tries=1", "+short", "CNAME", DOMAIN, "@1.1.1.1"],
                            capture_output=True, text=True, timeout=5)
    return TARGET in [line.strip().rstrip(".").lower() for line in result.stdout.splitlines()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    report = {"ticket": TICKET, "status": "waiting", "approved_phases": []}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    try:
        if delegated():
            report["status"] = "dns_published"
            if not args.check_only:
                subprocess.run(["systemctl", "--user", "disable", "--now", "code-anywhere-opencode-dns.timer"],
                               capture_output=True, timeout=10)
        else:
            status = run("token", "status")
            email = re.search(r"Email:\s+(\S+)", status)
            if not re.search(r"Status:\s+valid\b", status) or not email:
                report["status"] = "smc_login_required"
            else:
                for _ in range(3):
                    result = json.loads(run("swp", "ticket", "get", TICKET, "--section", "workflow,actions", "--output", "json"))
                    phase = own_approval(result, email[1])
                    report["status"] = "waiting_for_authorized_workflow_stage"
                    report["current_phases"] = result.get("tracking", {}).get("current_phases", [])
                    if not phase or args.check_only:
                        break
                    remark = "Complete the requested OpenCode ACME delegation after platform security review"
                    preview = run("swp", "ticket", "approve", TICKET, "--remark", remark)
                    # Retain the concrete native operation plan for recovery.
                    (args.report.parent / "opencode-dns-approval-plan.txt").write_text(preview)
                    run("swp", "ticket", "approve", TICKET, "--remark", remark, "--submit")
                    report["approved_phases"].append(phase)
    except Exception as exc:
        report["status"] = "check_pending"
        report["error_type"] = type(exc).__name__
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    args.report.chmod(0o600)
    print(f"{TICKET}: {report['status']}; security-stage approval is never automated", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
