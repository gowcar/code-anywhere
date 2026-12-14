#!/usr/bin/env python3
"""Wait for approved DNS delegation before starting public-CA issuance.

This performs public DNS reads only. It cannot approve or alter a workflow.
"""
import argparse
import subprocess
import time

NAME = "_acme-challenge.codeanywhere.buddy.shopee.io"
TARGET = "_acme-challenge.work-ca-internal.sxf.im"


def delegated():
    for resolver in ["1.1.1.1", "8.8.8.8"]:
        try:
            result = subprocess.run(["/usr/bin/dig", "+time=3", "+tries=1", "+short", "CNAME", NAME, "@" + resolver],
                                    capture_output=True, text=True, timeout=5, check=True)
            if TARGET in [line.strip().rstrip(".").lower() for line in result.stdout.splitlines()]:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    while not delegated():
        print("Waiting for approved public ACME CNAME (SWP-13011341); application A remains private", flush=True)
        if args.check:
            return 1
        time.sleep(30)
    print("Approved ACME DNS delegation is visible; HTTPS may start", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
