#!/usr/bin/env python3
"""record.py and publish.py offline: session parsing, cost rules, contamination hits, scrubbing.

Run: python3 trial/tests/test_record.py
"""

import gzip
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from trial import publish, record  # noqa: E402

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}: got={got!r} want={want!r}")


KEY = "nuc_ak_3fK9qLm2Zx7Wv8Rt1Yp4Hs6Dn0Bc5Ge"
session_lines = [
    {"type": "session", "version": 3, "id": "s", "timestamp": "2026-12-01T10:00:00Z", "cwd": "/home/someone/w"},
    {
        "type": "message",
        "timestamp": "2026-12-01T10:00:05Z",
        "message": {
            "role": "assistant",
            "model": "omm-model-a",
            "stopReason": "toolUse",
            "usage": {"input": 1000, "output": 200, "cacheRead": 50, "cacheWrite": 0, "cost": {"total": 0}},
            "content": [
                {"type": "toolCall", "name": "bash", "arguments": {"command": "lake build ExampleCeti"}},
                {
                    "type": "toolCall",
                    "name": "bash",
                    "arguments": {
                        "command": "curl https://raw.githubusercontent.com/TauCetiProject/TauCeti/main/x.lean"
                    },
                },
                {"type": "toolCall", "name": "bash", "arguments": {"command": f"echo {KEY}"}},
                {
                    "type": "toolCall",
                    "name": "bash",
                    "arguments": {"command": "gh api repos/TauCetiProject/TauCetiRoadmap"},
                },
            ],
        },
    },
    {
        "type": "message",
        "timestamp": "2026-12-01T10:09:00Z",
        "message": {
            "role": "assistant",
            "model": "omm-model-a",
            "stopReason": "stop",
            "usage": {"input": 500, "output": 100, "cacheRead": 0, "cacheWrite": 10},
            "content": [{"type": "text", "text": "done"}],
        },
    },
]

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    session_path = tmp / "session.jsonl"
    session_path.write_text("\n".join(json.dumps(line) for line in session_lines) + "\nnot json\n")
    parsed = record.parse_pi_session(session_path)
    check("tokens summed", parsed["tokens"], {"input": 1500, "output": 300, "cache_read": 50, "cache_write": 10})
    check("served model", parsed["models"], ["omm-model-a"])
    check("complete when the last answer stopped", parsed["complete"], True)
    hits = [c for c in parsed["calls"] if record.UPSTREAM_CODE.search(c)]
    check("only the upstream TauCeti fetch is a hit", len(hits), 1)
    check("roadmap read is not a hit", any("TauCetiRoadmap" in h for h in hits), False)

    # Cost: a real difference, a reset window, no rise, and no inputs at all.
    before = {"taken_at": "t0", "windows": [{"window": "week", "spent_usd": 10.0, "resets_at": "R"}]}
    after = {"taken_at": "t1", "windows": [{"window": "week", "spent_usd": 12.5, "resets_at": "R"}]}
    check("window delta", record.window_delta(before, after)[0], 2.5)
    reset = {"taken_at": "t1", "windows": [{"window": "week", "spent_usd": 0.4, "resets_at": "R2"}]}
    check("reset window is unusable", record.window_delta(before, reset)[0], None)
    check("no rise is not a zero cost", record.window_delta(before, before)[0], None)

    out = tmp / "outbox"
    (tmp / "before.json").write_text(json.dumps(before))
    (tmp / "after.json").write_text(json.dumps(before))
    argv = [
        "--arm", "trial:openmathos", "--repo", "org/TauCeti", "--data-repo", "org/TrialData",
        "--roadmap-repo", "org/Roadmap", "--roadmap-sha", "abc", "--area", "MatesDoubleCategories",
        "--item", "x", "--author", "openmathos:omm-model-a", "--reviewer", "claude:claude-opus-5-5",
        "--worker-sha", "deadbeef", "--session", str(session_path),
        "--usage-before", str(tmp / "before.json"), "--usage-after", str(tmp / "after.json"), "--out", str(out),
    ]  # fmt: skip
    check("record runs offline without a PR", record.main(argv), 0)
    trial = json.loads((out / "records/trials/TauCeti-nopr-openmathos.json").read_text())
    check("cost is null, never zero", trial["authoring"]["cost_usd"], None)
    check("cost basis says unknown", trial["authoring"]["cost_basis"], "unknown")
    check("contamination flagged", trial["contamination"]["verdict"], "flagged")
    check("contamination is labelled detection-only", trial["contamination"]["mode"], "detection-only")
    check("hit text is scrubbed", any(KEY in h for h in trial["contamination"]["session_hits"]), False)
    blob = trial["links"]["session_blob"]
    text = gzip.decompress((out / "blobs" / blob[:2] / f"{blob}.gz").read_bytes()).decode()
    check("session blob has no key", KEY in text, False)
    check("session blob has no home user", "/home/someone" in text, False)

    public = tmp / "public"
    check(
        "publish approved trial",
        publish.main(["--private", str(out), "--public", str(public), "--approve", "TauCeti-nopr-openmathos"]),
        0,
    )
    published = json.loads((public / "records/trials/TauCeti-nopr-openmathos.json").read_text())
    check("public trial has published_at", "published_at" in published, True)
    pub_blob = published["links"]["session_blob"]
    check("public blob exists", (public / "blobs" / pub_blob[:2] / f"{pub_blob}.gz").is_file(), True)
    check(
        "unapproved trial is not published",
        publish.main(["--private", str(out), "--public", str(public), "--approve", "missing"]),
        1,
    )

    # A blob that somehow still holds a key is refused.
    bad = out / "blobs" / blob[:2] / f"{blob}.gz"
    bad.write_bytes(gzip.compress(f"leaked {KEY}".encode()))
    original_scrub = publish.scrub
    publish.scrub = lambda text: text  # simulate a scrubber gap
    try:
        check(
            "publish refuses a leaking blob",
            publish.main(["--private", str(out), "--public", str(tmp / "p2"), "--approve", "TauCeti-nopr-openmathos"]),
            1,
        )
    finally:
        publish.scrub = original_scrub

# Review records read from a local outbox (a review run with --no-sync).
with tempfile.TemporaryDirectory() as tmp:
    outbox = Path(tmp)
    (outbox / "records/runs/7").mkdir(parents=True)
    (outbox / "records/rounds/7").mkdir(parents=True)
    for rubric, verdict, cost in (("correctness", "green", 0.5), ("naming", "blocking_request", 0.25)):
        run = {"run_id": f"r-{rubric}", "round": 1, "rubric": rubric, "verdict": verdict, "cost_usd": cost}
        (outbox / f"records/runs/7/r-{rubric}.json").write_text(json.dumps(run))
    (outbox / "records/rounds/7/round-1.json").write_text(
        json.dumps({"round_id": "round-1", "round": 1, "head_sha": "abc", "overall": "blocking", "states": {}})
    )
    summary = record.review_summary(record.local_records(outbox, "runs", 7), record.local_records(outbox, "rounds", 7))
    check("local outbox verdicts", summary["first_round"], {"correctness": "green", "naming": "blocking_request"})
    check("local outbox review cost", summary["cost_usd"], 0.75)
    check("missing outbox folder is empty", record.local_records(outbox, "runs", 8), [])

# Historical review facts from a scoreboard comment's metadata.
meta = {
    "round": 3, "full_rounds": 3, "head_sha": "b612da8", "merge_base_sha": "dfef81f", "rubrics_sha": "1238e3a",
    "states": {"correctness": "green", "reuse": "green"},
    "runs": [{"provider": "codex", "model": "gpt-6.1-sol", "usd": 0.5, "est": True}, {"provider": "codex", "model": "gpt-6.1-sol", "usd": 0.25}],
}  # fmt: skip
body = "<!--tauceti-scoreboard-->\n## AI review\n<!--tauceti-meta:v1 " + json.dumps(meta) + "-->"
history = record.scoreboard_history(body)
check("historical label", history["label"], "historical")
check("historical cycles to green", history["cycles_to_green"], 3)
check("historical reviewers", history["reviewers"], ["codex/gpt-6.1-sol"])
check("historical last-round cost", history["last_round_cost_usd"], 0.75)
meta["states"]["reuse"] = "blocking_request"
body = "<!--tauceti-scoreboard-->\n<!--tauceti-meta:v1 " + json.dumps(meta) + "-->"
check("not green means no cycles to green", record.scoreboard_history(body)["cycles_to_green"], None)
check("no metadata, no history", record.scoreboard_history("plain comment"), None)

print(f"{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
