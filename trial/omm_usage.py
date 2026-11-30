"""Snapshot an Open Math OS team's model spend, for costing a round by before/after difference.

    OPENMATHOS_PLATFORM_KEY=nuc_oc_... python3 -m trial.omm_usage --team TEAM_ID > before.json

Run this on the host, never in the trial VM or container: a platform key (nuc_oc_) acts as you in
every team you belong to, which is far more than a round may hold. The model API key (nuc_ak_) the
round uses cannot read usage.

`POST /v1/org_model_usage` reports the whole team's spend in a 5-hour and a weekly window, so the
difference covers every member's calls in between; record.py marks the figure as not exclusive.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.request

BASE_URL = "https://os.openmathmodel.org/v1"


def snapshot(team: str, key: str, timeout: float = 30.0) -> dict:
    request = urllib.request.Request(
        f"{BASE_URL}/org_model_usage",
        data=json.dumps({"team": team}).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "tauceti-trial"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        usage = json.load(response)
    return {
        "taken_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "team": team,
        "windows": usage.get("windows", []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--team", required=True, help="the Open Math team id")
    args = parser.parse_args(argv)
    key = os.environ.get("OPENMATHOS_PLATFORM_KEY", "").strip()
    if not key.startswith("nuc_oc_"):
        print("set OPENMATHOS_PLATFORM_KEY to a nuc_oc_ platform key (host only)", file=sys.stderr)
        return 2
    json.dump(snapshot(args.team, key), sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
