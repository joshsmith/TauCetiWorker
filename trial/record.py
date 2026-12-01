"""Build one tauceti.trial/v1 record for an authoring attempt and write it to an outbox.

The outbox has TauCetiData's layout (records/trials/<id>.json, blobs/<aa>/<sha256>.gz), so it is
drained into the private TrialData repository like the review engine's own outbox. The record
points at review records by id; it never copies them. The PR may live in the trial project or in
TauCetiProject/TauCeti, and its review records in TrialData or upstream TauCetiData, so an
existing upstream PR can serve as a baseline arm.

    python3 -m trial.record --arm trial:openmathos --repo ORG/TauCeti --pr 3 \\
        --data-repo ORG/TrialData --roadmap-repo ORG/TauCetiRoadmap --roadmap-sha SHA \\
        --area MatesDoubleCategories --item compare-composite-path-adjunctions \\
        --author openmathos:MODEL --reviewer claude:claude-opus-5-5 --worker-sha SHA \\
        --session pi-session.jsonl --usage-before before.json --usage-after after.json \\
        --reference-pr TauCetiProject/TauCeti#48338 --out outbox/

Codex and Claude transcripts are parsed with the worker's own cost model, which needs the
worker's dependencies: run those through `uv run --with-editable . python -m trial.record`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import gzip
import hashlib
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

from .scrub import scrub

SCHEMA = "tauceti.trial/v1"

# A model's own tool call that reaches upstream TauCeti's code. The roadmap, review engine and tools
# repositories are ordinary inputs and do not count; nor does the worker's Lake cache fetch, which
# the worker runs, not the model.
UPSTREAM_CODE = re.compile(
    r"(?:github\.com|githubusercontent\.com|api\.github\.com/repos)/TauCetiProject/TauCeti(?![\w-])"
    r"|\bgh\s+(?:repo\s+clone|api|pr\s+\w+|browse)\b[^\n]*TauCetiProject/TauCeti(?![\w-])"
    r"|\bgh\s+search\s+code\b"
    r"|\bgit\s+(?:clone|fetch|remote\s+add)\b[^\n]*TauCetiProject/TauCeti(?![\w-])",
)

DECLARATION = re.compile(
    r"^(?:@\[[^\]]*\]\s*)?(?:(?:private|protected|noncomputable|nonrec|partial)\s+)*"
    r"(?:theorem|lemma|def|abbrev|instance|structure|class|inductive)\b",
    re.M,
)


def gh(args: list[str], *, accept: str | None = None) -> str | None:
    argv = ["gh", "api", *args] if accept is None else ["gh", "api", "-H", f"Accept: {accept}", *args]
    result = subprocess.run(argv, capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else None


def local_records(outbox: Path, kind: str, pr: int) -> list[dict]:
    """run.v1 or round.v1 records for one PR from a review store's outbox not yet synced anywhere."""
    folder = outbox / "records" / kind / str(pr)
    return [json.loads(f.read_text()) for f in sorted(folder.glob("*.json"))] if folder.is_dir() else []


def fetch_records(data_repo: str, kind: str, pr: int) -> list[dict]:
    """run.v1 or round.v1 records for one PR, read through the API (TauCetiData is ~0.5 GB)."""
    listing = gh([f"repos/{data_repo}/git/trees/HEAD:records/{kind}/{pr}"])
    if not listing:
        return []
    records = []
    for entry in json.loads(listing).get("tree", []):
        if entry.get("type") == "blob" and entry["path"].endswith(".json"):
            path = urllib.parse.quote(f"records/{kind}/{pr}/{entry['path']}")
            text = gh([f"repos/{data_repo}/contents/{path}"], accept="application/vnd.github.raw")
            if text:
                records.append(json.loads(text))
    return records


def pr_facts(repo: str, pr: int) -> dict:
    out = subprocess.run(
        ["gh", "pr", "view", str(pr), "-R", repo, "--json", "url,state,title,mergedAt,closedAt,createdAt,baseRefOid"],
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout) if out.returncode == 0 else {}


def pr_added_text(spec: str) -> str:
    """Added lines of the .lean files in a PR (`owner/repo#N`)."""
    repo, number = spec.rsplit("#", 1)
    out = subprocess.run(["gh", "pr", "diff", number, "-R", repo], capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"cannot read the diff of {spec}: {out.stderr.strip()}")
    lines, in_lean = [], False
    for line in out.stdout.splitlines():
        if line.startswith("+++ "):
            in_lean = line.endswith(".lean")
        elif in_lean and line.startswith("+") and not line.startswith("+++"):
            lines.append(line[1:])
    return "\n".join(lines)


def pins(repo: str, sha: str | None) -> dict:
    result = {"content_base_sha": sha, "lean_toolchain": None, "mathlib_rev": None}
    if not sha:
        return result
    toolchain = gh([f"repos/{repo}/contents/lean-toolchain?ref={sha}"], accept="application/vnd.github.raw")
    manifest = gh([f"repos/{repo}/contents/lake-manifest.json?ref={sha}"], accept="application/vnd.github.raw")
    result["lean_toolchain"] = toolchain.strip() if toolchain else None
    if manifest:
        for package in json.loads(manifest).get("packages", []):
            if package.get("name") == "mathlib":
                result["mathlib_rev"] = package.get("rev")
    return result


SCOREBOARD_META = re.compile(r"<!--tauceti-meta:v1 (\{.*?\})-->", re.S)


def scoreboard_history(body: str) -> dict | None:
    """The historical review facts a PR's scoreboard comment carries, labelled as such.

    The scoreboard is edited in place, so only its final state survives: the round it reached,
    the head and rubrics it reviewed, and the last round's runs. It does not give earlier
    rounds' verdicts; those need the run records."""
    match = SCOREBOARD_META.search(body or "")
    if not match:
        return None
    meta = json.loads(match.group(1))
    runs = meta.get("runs") or []
    states = meta.get("states") or {}
    green = bool(states) and all(state == "green" for state in states.values())
    return {
        "label": "historical",
        "source": "scoreboard",
        "rounds": meta.get("round"),
        "full_rounds": meta.get("full_rounds"),
        "cycles_to_green": meta.get("round") if green else None,
        "final_head": meta.get("head_sha"),
        "merge_base_sha": meta.get("merge_base_sha"),
        "rubrics_sha": meta.get("rubrics_sha"),
        "rubrics_version": meta.get("rubrics_version"),
        "reviewers": sorted({f"{r.get('provider')}/{r.get('model')}" for r in runs}),
        "final_states": states,
        "last_round_cost_usd": round(sum(r.get("usd") or 0 for r in runs), 6) if runs else None,
        "cost_estimated": any(r.get("est") for r in runs),
        "recorded_at": meta.get("ts"),
    }


def fetch_scoreboard_history(spec: str) -> dict | None:
    repo, number = spec.rsplit("#", 1)
    out = gh([f"repos/{repo}/issues/{number}/comments?per_page=100", "--paginate"])
    if not out:
        return None
    comments = json.loads(out.replace("][", ","))  # --paginate concatenates JSON arrays
    for comment in reversed(comments):
        if (comment.get("body") or "").startswith("<!--tauceti-scoreboard-->"):
            history = scoreboard_history(comment["body"])
            if history:
                history["pr"] = spec
                history["comment_url"] = comment.get("html_url")
                return history
    return None


def review_summary(runs: list[dict], rounds: list[dict]) -> dict:
    rounds = sorted(rounds, key=lambda r: (r.get("round") or 0, r.get("ts") or ""))
    first = rounds[0].get("round") if rounds else None
    first_runs = [r for r in runs if r.get("round") == first] if first is not None else []
    green = next((i + 1 for i, r in enumerate(rounds) if r.get("overall") == "green"), None)
    heads = [r.get("head_sha") for r in rounds if r.get("head_sha")]
    costs = [r["cost_usd"] for r in runs if isinstance(r.get("cost_usd"), (int, float))]
    return {
        "round_ids": [r["round_id"] for r in rounds],
        "run_ids": sorted(r["run_id"] for r in runs),
        "first_round": {r["rubric"]: r["verdict"] for r in first_runs},
        "final": dict(rounds[-1].get("states") or {}) if rounds else {},
        "cycles_to_green": green,
        "fix_rounds": max(len(dict.fromkeys(heads)) - 1, 0),
        "cost_usd": round(sum(costs), 6) if costs else None,
        "prices_sha": next((r.get("prices_sha") for r in runs if r.get("prices_sha")), None),
    }


def parse_pi_session(path: Path) -> dict:
    tokens = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    models, calls, cost, last_stop, started, ended = [], [], 0.0, None, None, None
    for line in path.read_text().splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        stamp = entry.get("timestamp")
        started = started or stamp
        ended = stamp or ended
        message = entry.get("message") or {}
        usage = entry.get("usage") if entry.get("type") == "usage" else message.get("usage")
        if isinstance(usage, dict):
            for ours, theirs in (
                ("input", "input"),
                ("output", "output"),
                ("cache_read", "cacheRead"),
                ("cache_write", "cacheWrite"),
            ):
                tokens[ours] += int(usage.get(theirs) or 0)
            cost += float((usage.get("cost") or {}).get("total") or 0)
        if message.get("role") == "assistant":
            if message.get("model") and message["model"] not in models:
                models.append(message["model"])
            last_stop = message.get("stopReason")
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "toolCall":
                    calls.append(f"{block.get('name')}: {json.dumps(block.get('arguments'), ensure_ascii=False)}")
    return {
        "tokens": tokens,
        "models": models,
        "calls": calls,
        "session_cost": cost,
        "complete": last_stop == "stop",
        "started": started,
        "ended": ended,
    }


def parse_worker_transcript(path: Path, kind: str) -> dict:
    from tauceti_worker import cost_model  # needs the worker's environment (see module docstring)

    parsed = (cost_model._parse_codex if kind == "codex" else cost_model._parse_claude)(path)
    calls = [f"{c.name}: {c.command}" for c in parsed.tools]
    tokens = parsed.tokens
    return {
        "tokens": {
            "input": tokens.get("input_tokens", 0),
            "output": tokens.get("output_tokens", 0),
            "cache_read": tokens.get("cached_input_tokens", 0),
            "cache_write": tokens.get("cache_write_input_tokens", 0),
        },
        "models": [parsed.model] if parsed.model else [],
        "calls": calls,
        "session_cost": 0.0,
        "api_equivalent_usd": cost_model._api_cost(kind, parsed.model, tokens, parsed.ended),
        "complete": parsed.ended is not None,
        "started": parsed.started.isoformat() if parsed.started else None,
        "ended": parsed.ended.isoformat() if parsed.ended else None,
    }


def window_delta(before: dict, after: dict, window: str = "week") -> tuple[float | None, str]:
    """Team spend between two org_model_usage snapshots, or None with the reason it is unusable."""

    def pick(snapshot):
        return next((w for w in snapshot.get("windows", []) if w.get("window") == window), None)

    a, b = pick(before), pick(after)
    if a is None or b is None:
        return None, f"no {window} window in both snapshots"
    if a.get("resets_at") != b.get("resets_at"):
        return None, f"the {window} window reset between snapshots"
    delta = round(float(b["spent_usd"]) - float(a["spent_usd"]), 6)
    if delta <= 0:
        return None, f"team {window} spend did not rise ({delta}); the round's usage is not attributable"
    return (
        delta,
        f"team {window}-window difference, {before['taken_at']} to {after['taken_at']}; includes any other member's use",
    )


def authoring_cost(args, session: dict) -> dict:
    """Never a silent zero: a cost is either measured with its basis named, or null with the reason."""
    if args.provider_cost is not None:
        return {"cost_usd": args.provider_cost, "cost_basis": "provider-reported", "cost_note": args.provider_cost_note}
    if session.get("api_equivalent_usd"):
        return {
            "cost_usd": round(session["api_equivalent_usd"], 6),
            "cost_basis": "api-equivalent",
            "cost_note": "worker cost model at the dated price table",
        }
    if args.usage_before and args.usage_after:
        delta, note = window_delta(
            json.loads(Path(args.usage_before).read_text()), json.loads(Path(args.usage_after).read_text())
        )
        return {
            "cost_usd": delta,
            "cost_basis": "team-window-delta" if delta is not None else "unknown",
            "cost_note": note,
            "cost_exclusive": None,
        }
    return {"cost_usd": None, "cost_basis": "unknown", "cost_note": "no provider cost and no usage snapshots supplied"}


def declarations(text: str) -> list[str]:
    starts = [m.start() for m in DECLARATION.finditer(text)]
    blocks = [text[s:e] for s, e in zip(starts, starts[1:] + [len(text)], strict=True)]
    return [normalize(b) for b in blocks if len(b.strip()) > 40]


def normalize(block: str) -> str:
    block = re.sub(r"/-.*?-/", " ", block, flags=re.S)
    block = re.sub(r"--[^\n]*", " ", block)
    return re.sub(r"\s+", " ", block).strip()


def max_similarity(added: str, reference: str) -> float | None:
    ours, theirs = declarations(added), declarations(reference)
    if not ours or not theirs:
        return None
    best = 0.0
    for a in ours:
        matcher = difflib.SequenceMatcher(None, a, autojunk=False)
        for b in theirs:
            matcher.set_seq2(b)
            if matcher.real_quick_ratio() > best and matcher.quick_ratio() > best:
                best = max(best, matcher.ratio())
    return round(best, 3)


def write_blob(outbox: Path, text: str) -> str:
    data = scrub(text).encode()
    sha = hashlib.sha256(data).hexdigest()
    path = outbox / "blobs" / sha[:2] / f"{sha}.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(gzip.compress(data, mtime=0))
    return sha


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--arm", required=True, help="trial:<label>")
    p.add_argument("--repo", required=True, help="the PR's repository: the trial project or TauCetiProject/TauCeti")
    p.add_argument("--pr", type=int)
    p.add_argument(
        "--data-repo", required=True, help="where its run/round records are: TrialData or TauCetiProject/TauCetiData"
    )
    p.add_argument(
        "--records-dir",
        type=Path,
        help="read the run/round records from this review outbox instead of --data-repo "
        "(a review run with --no-sync); --data-repo still names where they will be published",
    )
    p.add_argument("--roadmap-repo", required=True)
    p.add_argument("--roadmap-sha", required=True)
    p.add_argument("--area", required=True)
    p.add_argument("--item", action="append", default=[])
    p.add_argument("--upstream-status", choices=["implemented", "unimplemented", "partial"])
    p.add_argument("--author", required=True, help="provider:model as requested")
    p.add_argument("--effort")
    p.add_argument("--reviewer", required=True, help="provider:model")
    p.add_argument("--worker-sha", required=True)
    p.add_argument("--image-digest")
    p.add_argument("--pi-version")
    p.add_argument("--base-sha", help="content base commit; default: the first review's merge base, else the PR base")
    p.add_argument("--session", type=Path, help="pi session .jsonl, or a Codex/Claude transcript")
    p.add_argument("--session-format", choices=["pi", "codex", "claude"], default="pi")
    p.add_argument("--worker-log", type=Path)
    p.add_argument("--usage-before")
    p.add_argument("--usage-after")
    p.add_argument("--provider-cost", type=float, help="USD the provider reported for the round, if it does")
    p.add_argument("--provider-cost-note")
    p.add_argument("--authoring-rounds", type=int)
    ref = p.add_mutually_exclusive_group()
    ref.add_argument("--reference-pr", help="owner/repo#N whose added Lean the PR is compared against")
    ref.add_argument("--reference-dir", type=Path, help="directory of reference .lean files")
    p.add_argument("--reference-sha")
    p.add_argument(
        "--historical-from",
        metavar="OWNER/REPO#N",
        help="also record the review history in that PR's scoreboard, labelled historical (e.g. the Codex PR)",
    )
    p.add_argument("--outcome", choices=["green", "merged", "open", "abandoned", "budget", "no-pr", "error"])
    p.add_argument("--out", type=Path, required=True, help="outbox directory")
    args = p.parse_args(argv)

    author_provider, _, author_model = args.author.partition(":")
    reviewer_provider, _, reviewer_model = args.reviewer.partition(":")
    label = args.arm.split(":", 1)[-1]
    trial_id = f"{args.repo.split('/')[1]}-{args.pr if args.pr else 'nopr'}-{label}"

    load = (
        (lambda kind, pr: local_records(args.records_dir, kind, pr))
        if args.records_dir
        else (lambda kind, pr: fetch_records(args.data_repo, kind, pr))
    )
    runs = load("runs", args.pr) if args.pr else []
    rounds = load("rounds", args.pr) if args.pr else []
    facts = pr_facts(args.repo, args.pr) if args.pr else {}
    first_merge_base = next(
        (
            r.get("merge_base_sha")
            for r in sorted(runs, key=lambda r: r.get("started_at") or "")
            if r.get("merge_base_sha")
        ),
        None,
    )
    base = args.base_sha or first_merge_base or facts.get("baseRefOid")

    session = {"tokens": None, "models": [], "calls": [], "complete": None, "started": None, "ended": None}
    if args.session:
        session = (
            parse_pi_session(args.session)
            if args.session_format == "pi"
            else parse_worker_transcript(args.session, args.session_format)
        )

    hits = [scrub(c)[:300] for c in session["calls"] if UPSTREAM_CODE.search(c)]
    similarity = None
    if args.pr and (args.reference_pr or args.reference_dir):
        added = pr_added_text(f"{args.repo}#{args.pr}")
        if args.reference_pr:
            reference = pr_added_text(args.reference_pr)
        else:
            reference = "\n".join(f.read_text(errors="replace") for f in sorted(args.reference_dir.rglob("*.lean")))
        similarity = max_similarity(added, reference)
    checked = args.session is not None
    verdict = "not-checked" if not checked else ("flagged" if hits or (similarity or 0) >= 0.9 else "clean")

    if args.outcome:
        outcome = args.outcome
    elif not args.pr:
        outcome = "no-pr"
    elif facts.get("mergedAt") or str(facts.get("title", "")).startswith("[Merged by Bors]"):
        outcome = "merged"
    elif facts.get("state") == "OPEN":
        outcome = "open"
    else:
        outcome = "abandoned"
    review = review_summary(runs, rounds)
    if review["cycles_to_green"] is not None and outcome in ("open", "merged"):
        outcome = "green" if outcome == "open" else outcome

    record = {
        "schema": SCHEMA,
        "trial_id": trial_id,
        "arm": args.arm,
        "repo": args.repo,
        "pr": args.pr,
        "pr_url": facts.get("url"),
        "target": {
            "roadmap_repo": args.roadmap_repo,
            "roadmap_sha": args.roadmap_sha,
            "area": args.area,
            "items": args.item,
            "upstream_status": args.upstream_status,
        },
        "author": {
            "provider": author_provider,
            "model": author_model,
            "model_served": session["models"] or None,
            "effort": args.effort,
        },
        "reviewer": {"provider": reviewer_provider, "model": reviewer_model},
        "pins": {
            "worker_sha": args.worker_sha,
            "image_digest": args.image_digest,
            "pi_version": args.pi_version,
            "rubrics_repo": next((r.get("rubrics_repo") for r in runs if r.get("rubrics_repo")), None),
            "rubrics_sha": next((r.get("rubrics_sha") for r in runs if r.get("rubrics_sha")), None),
            "rubrics_version": next((r.get("rubrics_version") for r in runs if r.get("rubrics_version")), None),
            **pins(args.repo, base),
        },
        "review": {
            "data_repo": args.data_repo,
            **review,
            "records_found": bool(runs or rounds),
            "historical": fetch_scoreboard_history(args.historical_from) if args.historical_from else None,
        },
        "authoring": {
            "rounds": args.authoring_rounds,
            "tokens": session["tokens"],
            **authoring_cost(args, session),
        },
        "contamination": {
            # Rounds run without network prevention: the model could reach upstream. These fields
            # detect contamination after the fact (session scan, similarity); they prevent nothing.
            "mode": "detection-only",
            "verdict": verdict,
            "session_hits": hits,
            "max_similarity": similarity,
            "reference": args.reference_pr or (str(args.reference_dir) if args.reference_dir else None),
            "reference_sha": args.reference_sha,
            "session_log_complete": session["complete"],
        },
        "outcome": outcome,
        "links": {
            "session_blob": write_blob(args.out, args.session.read_text(errors="replace")) if args.session else None,
            "worker_log_blob": write_blob(args.out, args.worker_log.read_text(errors="replace"))
            if args.worker_log
            else None,
        },
        "started_at": session["started"] or facts.get("createdAt"),
        "ended_at": session["ended"] or facts.get("closedAt"),
        "recorded_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "fidelity": "exact" if checked and (runs or rounds) else "reconstructed",
    }
    path = args.out / "records" / "trials" / f"{trial_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {path}")
    if not record["review"]["records_found"]:
        print(
            f"note: {args.data_repo} has no run/round records for PR {args.pr}; review fields are empty",
            file=sys.stderr,
        )
    if record["authoring"]["cost_usd"] is None:
        print(f"note: authoring cost unknown: {record['authoring']['cost_note']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
