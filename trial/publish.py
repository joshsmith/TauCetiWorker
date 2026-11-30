"""Copy reviewed trials from the private TrialData checkout to a public one, scrubbed again.

    python3 -m trial.publish --private ~/TrialData --public ~/TrialDataPublic \\
        --approve TauCeti-3-openmathos [--approve ...]

Only trials named with --approve are copied: read their session logs in the private repository
first. For each one this copies the trial record, the run/round records it points at, and every
blob they reference. Each blob is scrubbed again; one that still contains a credential shape is
refused and nothing for that trial is written. Re-scrubbing can change a blob's content hash, so
references are rewritten to the public copy's keys. Nothing is committed or pushed: inspect the
public checkout, then commit and push it yourself.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import sys
from pathlib import Path

from .scrub import leaks, scrub

BLOB_FIELDS = ("transcript_blob", "diff_blob", "scoreboard_blob", "session_blob", "worker_log_blob")


class Refused(Exception):
    pass


def read_blob(root: Path, key: str) -> str:
    return gzip.decompress((root / "blobs" / key[:2] / f"{key}.gz").read_bytes()).decode()


def public_blob(private: Path, key: str, staged: dict[Path, bytes]) -> str:
    text = scrub(read_blob(private, key))
    if found := leaks(text):
        raise Refused(f"blob {key[:12]} still holds credential-shaped text after scrubbing: {found}")
    data = text.encode()
    new = hashlib.sha256(data).hexdigest()
    staged[Path("blobs") / new[:2] / f"{new}.gz"] = gzip.compress(data, mtime=0)
    return new


def rewrite(record: dict, private: Path, staged: dict[Path, bytes]) -> dict:
    """The record with every blob reference replaced by its scrubbed public key, string fields scrubbed."""
    text = scrub(json.dumps(record, ensure_ascii=False))
    if found := leaks(text):
        raise Refused(f"record {record.get('trial_id') or record.get('run_id')} holds credential-shaped text: {found}")
    out = json.loads(text)
    for holder in (out, out.get("links") or {}):
        for field in BLOB_FIELDS:
            if holder.get(field):
                holder[field] = public_blob(private, holder[field], staged)
    return out


def stage_trial(private: Path, trial_id: str) -> dict[Path, bytes]:
    staged: dict[Path, bytes] = {}
    path = private / "records" / "trials" / f"{trial_id}.json"
    if not path.is_file():
        raise Refused(f"no trial record {path}")
    trial = json.loads(path.read_text())
    pr = trial.get("pr")
    review = trial.get("review") or {}
    # Review records are copied only when they live in the private repository with the trial;
    # a trial pointing at upstream TauCetiData already references public records.
    for kind, ids, key in (
        ("runs", review.get("run_ids") or [], "run_id"),
        ("rounds", review.get("round_ids") or [], "round_id"),
    ):
        for rid in ids:
            source = private / "records" / kind / str(pr) / f"{rid}.json"
            if source.is_file():
                record = rewrite(json.loads(source.read_text()), private, staged)
                staged[Path("records") / kind / str(pr) / f"{record[key]}.json"] = (
                    json.dumps(record, indent=2) + "\n"
                ).encode()
    public_trial = rewrite(trial, private, staged)
    public_trial["published_at"] = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    staged[Path("records") / "trials" / f"{trial_id}.json"] = (
        json.dumps(public_trial, indent=2, ensure_ascii=False) + "\n"
    ).encode()
    return staged


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--private", type=Path, required=True, help="checkout of the private TrialData")
    p.add_argument("--public", type=Path, required=True, help="checkout of the public copy")
    p.add_argument(
        "--approve", action="append", required=True, metavar="TRIAL_ID", help="a trial whose logs you have read"
    )
    args = p.parse_args(argv)
    if args.private.resolve() == args.public.resolve():
        print("--private and --public must differ", file=sys.stderr)
        return 2
    status = 0
    for trial_id in args.approve:
        try:
            staged = stage_trial(args.private, trial_id)
        except Refused as error:
            print(f"refused {trial_id}: {error}", file=sys.stderr)
            status = 1
            continue
        for rel, data in staged.items():
            target = args.public / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        print(f"staged {trial_id}: {len(staged)} file(s) in {args.public}")
    if status == 0:
        print("review the public checkout, then commit and push it yourself")
    return status


if __name__ == "__main__":
    sys.exit(main())
