"""Scrub credentials and personal paths from text before it leaves this machine.

The patterns extend TauCetiReview's runner/archive.py redact() (same replacement text, so scrubbed
blobs read the same as TauCetiData's) with the credential shapes this trial handles: Open Math OS
model API keys (nuc_ak_) and platform keys (nuc_oc_), and bare GitHub fine-grained tokens. The
engine's own patterns catch these only in NAME=value form.
"""

from __future__ import annotations

import re

REDACTED = "[REDACTED]"

PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Open Math OS: model API keys and platform keys.
    (re.compile(r"\bnuc_(?:ak|oc)_[A-Za-z0-9_-]{6,}"), REDACTED),
    # GitHub: fine-grained, classic, OAuth, app-installation and refresh tokens.
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{8,}"), REDACTED),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}"), REDACTED),
    # Provider API keys (OpenAI/Anthropic/OpenRouter all start sk-), Slack bot tokens.
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), REDACTED),
    (re.compile(r"\bxox[bp]-[A-Za-z0-9-]{8,}"), REDACTED),
    # Authorization headers, whatever the token shape.
    (re.compile(r"(?i)\b(authorization:\s*(?:bearer|token)\s+)\S+"), r"\1" + REDACTED),
    # NAME=value for any variable whose name says it is a secret (archive.py's rule).
    (re.compile(r"\b([A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*)=\S+"), r"\1=" + REDACTED),
    # Home directories name the operator.
    (re.compile(r"(/home/|/Users/)[^/\s\"']+"), r"\1[user]"),
]

# Shapes that must never survive scrubbing; publish.py refuses a blob that still matches one.
LEAK_CHECKS = [p for p, _ in PATTERNS[:5]]


def scrub(text: str) -> str:
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def leaks(text: str) -> list[str]:
    """The credential-shaped substrings still present, truncated so a report never repeats one."""
    found = []
    for pattern in LEAK_CHECKS:
        found += [m.group(0)[:10] + "…" for m in pattern.finditer(text)]
    return found
