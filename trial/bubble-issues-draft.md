# Draft issues for kim-em/bubble (not filed)

Found while running TauCeti worker rounds under Bubble on native Linux: Ubuntu 24.04 arm64 in a
Tart VM (kernel 7.0, git 2.43.0, Incus from the Ubuntu archive), Bubble 0.7.31 at f3ca00c, driven
non-interactively by the worker through `tart exec`, with the worker's isolated `HOME`. Each
problem was worked around in the VM so the next one could surface; the workaround is noted.
Before filing, recheck each against Bubble's current main.

---

## 1. `bubble gh proxy start` fails without a systemd user session

**What happens.** Started from a session with no user systemd instance (a `tart exec`, cron
or service context, without lingering), the auth proxy unit cannot be installed:

```
Failed to connect to bus: No medium found
```

`automation.py` runs `systemctl --user …` and the round stops before any container work.

**Expected.** Either a clear preflight message naming the fix (`loginctl enable-linger $USER`,
with `XDG_RUNTIME_DIR=/run/user/$UID` and `DBUS_SESSION_BUS_ADDRESS` set), or a fallback that
runs the proxy as a supervised child process when no user bus is reachable.

**Workaround used.** `sudo loginctl enable-linger admin`, then export
`XDG_RUNTIME_DIR=/run/user/1000` and `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus`.

---

## 2. A container with no authorised SSH key is created silently

**What happens.** `collect_authorized_keys()` falls back to `~/.ssh/id_ed25519.pub`, then
`id_rsa.pub` / `id_ecdsa.pub`. When none exist (a fresh host, or a caller that runs Bubble under
an isolated `HOME`), it returns an empty list and the container comes up with SSH running but
nothing authorised. The first SSH step then fails with:

```
Permission denied (publickey).
```

**Expected.** Fail at creation with a message naming `BUBBLE_AUTHORIZED_KEYS` and
`[ssh] authorized_keys`, or have Bubble generate and use its own key pair under its state
directory, so it never depends on the caller's `~/.ssh`.

**Workaround used.** Generated an ed25519 key and set
`BUBBLE_AUTHORIZED_KEYS=/home/admin/.ssh/id_ed25519.pub`.

---

## 3. Lean dependency pre-population fails on native Linux: shared bare repos show as `nobody`

**What happens.** The `~/.bubble/git` bare repositories are mounted read-only at
`/shared/git/…` (`provisioning.py`). On a native Linux host the files belong to the host user
(uid 1000), which is outside the unprivileged container's id map, so inside the container they
are owned by `nobody`. The Lean hook's pre-populate clone (`hooks/lean.py`, `git -c
safe.directory=<bare> clone --reference <bare> file://<bare> …`) still fails for every package:

```
fatal: detected dubious ownership in repository at '/shared/git/leanprover/lean4-cli.git'
```

(likewise `quote4.git`, `proofwidgets4.git` and the rest). The command-scoped `safe.directory`
did not avoid it with the container's git 2.43.0; I did not establish why (possibly the
`file://` transport's `upload-pack` or the alternates path is checked separately). The hook
treats the failure as non-fatal, so Lake then clones Mathlib's dependencies through the GitHub
auth proxy, which correctly refuses them because the proxy is scoped to the project repository:

```
Repository mismatch: leanprover-community/mathlib4 != <owner>/<repo>
```

So on native Linux a Mathlib project cannot get its dependencies at all.

**Expected.** Mount the shared git directory with an idmapped (`shift=true`) disk device, or map
the host owner to the container user, so the repos are owned by `user` inside; failing that,
set `safe.directory` for `/shared/git/*` in the container's system git config. It may also be
worth making a failed pre-populate loud, since the fallback can never succeed through the proxy.

**Workaround used.** `chown` of each top-level bare repo to the container user's host-side uid
(1001001 here), keeping the host user's write access with `setfacl -R -m u:admin:rwX` plus a
default ACL. This avoids mapping the host user into the container.

---

## 4. The Lean allowlist lacks `release.lean-lang.org`

**What happens.** `LeanHook.network_domains()` lists `releases.lean-lang.org` but not
`release.lean-lang.org`, which current `elan` contacts when resolving a toolchain. Inside the
container `elan` times out:

```
Timeout was reached (Failed to connect to release.lean-lang.org:443 after 135160 ms: Could not connect to server)
```

**Expected.** Add `release.lean-lang.org` to the Lean hook's domains (or to the `elan` tool's
runtime domains).

**Workaround used.** Added it to `network.allowlist` in the Bubble config.

---

### Not yet an issue: toolchain download from `releases.lean-lang.org` timed out

With the four workarounds in place, `elan` then timed out downloading
`https://releases.lean-lang.org/lean4/v4.36.0-rc1/lean-4.36.0-rc1-linux_aarch64.tar.zst`
(`Connection timed out after 30007 milliseconds`), although that host is on the Lean list and
resolves to a single address. No Lean-hook output appeared in those runs, so the hook's domains
may not have been applied. Undiagnosed; diagnose before filing anything about it.
