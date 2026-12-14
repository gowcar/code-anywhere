#!/usr/bin/env python3
"""Create/bind the Guardian Thread before switching to split services."""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["CODE_ANYWHERE_ROLE"] = "guardian"

from src.guardian.bootstrap import bootstrap_guardian


if __name__ == "__main__":
    topic_id = asyncio.run(bootstrap_guardian())
    print(f"Guardian Thread ready: {topic_id}")
