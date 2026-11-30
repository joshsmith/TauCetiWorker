# Open Math OS trial tooling

Trial-only scripts for recording authoring trials in the shape of TauCetiData. Not part of the
worker package or the image; run them on the host with Python 3.11+ and an authenticated `gh`.

| Module | Does |
|---|---|
| `trial.omm_usage` | Snapshots the Open Math team's model spend. Host only: needs a `nuc_oc_` platform key. |
| `trial.record` | Builds one `tauceti.trial/v1` record (`schema/trial.v1.json`) into an outbox laid out like TauCetiData, with the scrubbed session log as a blob. The PR and its review records may be in the trial project or upstream. |
| `trial.publish` | Copies trials you have approved from the private TrialData to a public checkout, scrubbing every blob again and refusing any that still hold a credential. |
| `trial.scrub` | The scrubber: TauCetiReview's `redact()` rules plus bare `nuc_ak_`, `nuc_oc_` and GitHub tokens. |

Test: `python3 trial/tests/test_scrub.py`

A round's authoring cost is never recorded as zero. It is the provider's own figure when the
response reports one, the API-equivalent price for Codex/Claude, or the difference between two
`omm_usage` snapshots taken just before and after the round; otherwise it is null with the reason.
