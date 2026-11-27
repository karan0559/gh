"""Run an InsightPilot monitoring check once, for manual or operating-system scheduling."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="JSON file with a monitoring request")
    parser.add_argument("--base", default="http://127.0.0.1:8000", help="InsightPilot service URL")
    args = parser.parse_args()
    base = urlsplit(args.base)
    if base.scheme != "https" and not (base.scheme == "http" and base.hostname in {"127.0.0.1", "localhost", "::1"}):
        parser.error("Use HTTPS for a remote service, or HTTP on localhost.")
    key = os.environ.get("INSIGHTPILOT_ANALYST_KEY")
    if not key:
        parser.error("Set INSIGHTPILOT_ANALYST_KEY for the scheduled process.")
    try:
        config = json.loads(args.config.read_text(encoding="utf-8-sig"))
        response = httpx.post(
            f"{args.base.rstrip('/')}/v1/monitor/check",
            headers={"X-API-Key": key},
            json=config,
            timeout=45.0,
        )
        response.raise_for_status()
        result = response.json()
    except (OSError, ValueError, httpx.RequestError) as error:
        parser.exit(1, f"Monitoring check failed ({type(error).__name__}).\n")
    except httpx.HTTPStatusError as error:
        parser.exit(1, f"Monitoring check returned HTTP {error.response.status_code}.\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
