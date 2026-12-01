#!/bin/sh
# Native worker host for the trial VM, mirroring the tauceti Orb: Ubuntu 24.04, bubblewrap 0.13.1
# built into ~/.local/bin, the worker as a uv tool, elan, gh, Node 22 and pi 1.7.0. Runs inside
# the VM as `admin` (sudo), with this branch checked out at ~/TauCetiWorker:
#
#   tart exec -i tauceti-trial-host sh -c 'cat > ~/provision-host.sh && sh ~/provision-host.sh' \
#     < trial/vm/provision-host.sh
#
# With GH_TOKEN set (source the VM's ~/host.env first), it also does what the Orb's ~/.gitconfig
# does for the worker: gh as git's GitHub credential helper, and a commit identity.
set -eux
export PATH="$HOME/.local/bin:$HOME/.elan/bin:$HOME/.local/node/bin:$PATH"

sudo DEBIAN_FRONTEND=noninteractive apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq meson ninja-build libcap-dev pkg-config gcc \
  git curl xz-utils zstd unzip python3 ca-certificates

# bubblewrap 0.13.1 from the release tarball, as in the Orb.
if ! "$HOME/.local/bin/bwrap" --version 2>/dev/null | grep -q 0.13.1; then
  d=$(mktemp -d)
  curl -fsSL -o "$d/bw.tar.xz" https://github.com/containers/bubblewrap/releases/download/v0.13.1/bubblewrap-0.13.1.tar.xz
  tar -C "$d" -xf "$d/bw.tar.xz"
  (cd "$d/bubblewrap-0.13.1" && meson setup build --prefix="$HOME/.local" -Dman=disabled -Dtests=false \
     -Dbash_completion=disabled -Dzsh_completion=disabled && ninja -C build && ninja -C build install)
  rm -rf "$d"
fi

# Ubuntu 24.04 denies unprivileged user namespaces to unconfined binaries. Grant them to this
# bwrap only (the same shape as Ubuntu's own per-application userns profiles); the sysctl stays on.
sudo tee /etc/apparmor.d/home.admin.local.bwrap >/dev/null <<'EOF'
abi <abi/4.0>,
include <tunables/global>
profile tauceti-bwrap /home/admin/.local/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/tauceti-bwrap>
}
EOF
sudo apparmor_parser -r /etc/apparmor.d/home.admin.local.bwrap

# uv and elan.
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
command -v elan >/dev/null || curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh \
  | sh -s -- -y --default-toolchain none --no-modify-path

# gh, as a release binary.
if ! command -v gh >/dev/null; then
  v=2.106.0; d=$(mktemp -d)
  curl -fsSL -o "$d/gh.tgz" "https://github.com/cli/cli/releases/download/v$v/gh_${v}_linux_arm64.tar.gz"
  tar -C "$d" -xzf "$d/gh.tgz" && install -m 755 "$d/gh_${v}_linux_arm64/bin/gh" "$HOME/.local/bin/gh"
  rm -rf "$d"
fi

# Node 22 and pi 1.7.0 (pi needs a newer Node than Ubuntu's 18).
if ! command -v node >/dev/null; then
  v=v22.21.1; d=$(mktemp -d)
  curl -fsSL -o "$d/node.tar.xz" "https://nodejs.org/dist/$v/node-$v-linux-arm64.tar.xz"
  mkdir -p "$HOME/.local/node" && tar -C "$HOME/.local/node" --strip-components=1 -xf "$d/node.tar.xz"
  rm -rf "$d"
fi
npm install -g --prefix "$HOME/.local/node" @earendil-works/pi-coding-agent@1.7.0 >/dev/null

# The worker, as a uv tool from this branch's checkout.
uv tool install --force "$HOME/TauCetiWorker"

if [ -n "${GH_TOKEN:-}" ]; then
  gh auth setup-git
  id_login=$(gh api user --jq '"\(.id) \(.login)"')
  git config --global user.name "${id_login#* }"
  git config --global user.email "${id_login%% *}+${id_login#* }@users.noreply.github.com"
fi

bwrap --version; uv --version; elan --version; gh --version | head -1; node --version; pi --version; tauceti --help | head -1
