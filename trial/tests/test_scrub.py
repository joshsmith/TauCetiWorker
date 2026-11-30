#!/usr/bin/env python3
"""Every credential shape the trial handles is scrubbed, in every context it appears in a log.

Run: python3 trial/tests/test_scrub.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from trial.scrub import REDACTED, leaks, scrub  # noqa: E402

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}: got={got!r} want={want!r}")


# Synthetic values in the real formats; none is a live credential.
TOKENS = {
    "Open Math model API key": "nuc_ak_3fK9qLm2Zx7Wv8Rt1Yp4Hs6Dn0Bc5Ge",
    "Open Math platform key": "nuc_oc_A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6",
    "GitHub fine-grained token": "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123456789",
    "GitHub classic token": "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
}

# The contexts a token turns up in inside a pi session or worker log.
CONTEXTS = [
    "{t}",
    "token: {t}\n",
    '{{"apiKey": "{t}"}}',
    "curl -H 'Authorization: Bearer {t}' https://os.openmathmodel.org/v1/models",
    "git push https://x-access-token:{t}@github.com/org/repo.git",
    "({t})",
    "{t}.",
]

for label, token in TOKENS.items():
    for template in CONTEXTS:
        text = template.format(t=token)
        out = scrub(text)
        check(f"{label} removed from {template!r}", token in out, False)
        check(f"{label} leaves no credential shape in {template!r}", leaks(out), [])
    check(f"{label} replaced by the marker", REDACTED in scrub(token), True)

# NAME=value form, as the review engine's own rule handles it.
check("env assignment", scrub("OPENMATHOS_API_KEY=nuc_ak_xyzxyzxyz123"), f"OPENMATHOS_API_KEY={REDACTED}")
check("GH_TOKEN assignment", scrub("GH_TOKEN=github_pat_11AAAAAAAAAAAA"), f"GH_TOKEN={REDACTED}")

# Home paths name the operator.
check("macOS home", scrub("/Users/someone/forks/x"), "/Users/[user]/forks/x")
check("Linux home", scrub("/home/someone/.local/state"), "/home/[user]/.local/state")

# Ordinary text and Lean source are untouched.
lean = "theorem nuc_lemma (h : a = b) : b = a := h.symm\n-- see github.com/TauCetiProject/TauCeti"
check("Lean source unchanged", scrub(lean), lean)
check("short nuc_ prefix is not a key", scrub("nuc_ak_ is the key prefix"), "nuc_ak_ is the key prefix")

# leaks() reports a surviving credential without repeating it.
check("leaks() truncates", leaks("x nuc_ak_ABCDEFGHIJKLMNOP y"), ["nuc_ak_ABC…"])

print(f"{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
