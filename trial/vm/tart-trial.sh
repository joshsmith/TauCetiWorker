#!/bin/sh
# The Open Math trial VM: Ubuntu arm64 under Tart, its disk on the P7 drive.
#
#   trial/vm/tart-trial.sh check              # P7 mounted, Tart installed, free space
#   trial/vm/tart-trial.sh create             # clone the base image and size it (once)
#   trial/vm/tart-trial.sh snapshot LABEL     # instant APFS copy before a round
#   trial/vm/tart-trial.sh run                # start headless, keeping the Mac awake
#   trial/vm/tart-trial.sh stop               # flush and shut down the guest cleanly
#   trial/vm/tart-trial.sh restore LABEL      # replace the VM with a snapshot
#   trial/vm/tart-trial.sh bundle             # this worker branch as a git bundle for the VM
#
# Every command refuses to run unless P7 is mounted: with the drive absent, TART_HOME would
# otherwise be created on the internal disk under /Volumes.
set -eu

P7=/Volumes/P7
export TART_HOME="${TART_HOME:-$P7/tart}"
VM="${TAUCETI_TRIAL_VM:-tauceti-trial}"
BASE_IMAGE="${TAUCETI_TRIAL_IMAGE:-ghcr.io/cirruslabs/ubuntu:latest}"
CPUS="${TAUCETI_TRIAL_CPUS:-4}"         # the live Orb slice may use 10 of 14 cores
MEMORY_MIB="${TAUCETI_TRIAL_MEMORY_MIB:-12288}"
DISK_GB="${TAUCETI_TRIAL_DISK_GB:-250}"

die() {
	echo "tart-trial: $*" >&2
	exit 1
}

require_p7() {
	mount | grep -q " on $P7 (apfs" || die "$P7 is not mounted (refusing: TART_HOME would land on the internal disk)"
	case "$TART_HOME" in "$P7"/*) ;; *) die "TART_HOME=$TART_HOME is not on $P7" ;; esac
	mkdir -p "$TART_HOME"
	# Keep Spotlight off the VM images.
	[ -e "$TART_HOME/.metadata_never_index" ] || touch "$TART_HOME/.metadata_never_index"
}

require_tart() {
	command -v tart >/dev/null 2>&1 || die "tart is not installed (brew install cirruslabs/cli/tart)"
}

case "${1:-}" in
check)
	require_p7
	require_tart
	echo "TART_HOME=$TART_HOME ($(df -h "$P7" | awk 'NR==2 {print $4}') free on P7)"
	tart --version
	tart list
	;;
create)
	require_p7
	require_tart
	tart list --quiet 2>/dev/null | grep -qx "$VM" && die "$VM already exists"
	tart clone "$BASE_IMAGE" "$VM"
	tart set "$VM" --cpu "$CPUS" --memory "$MEMORY_MIB" --disk-size "$DISK_GB"
	echo "created $VM: $CPUS CPUs, $MEMORY_MIB MiB, ${DISK_GB} GB disk (sparse) in $TART_HOME"
	;;
snapshot)
	require_p7
	require_tart
	label="${2:?usage: snapshot LABEL}"
	tart list --quiet | grep -qx "$VM" || die "no VM $VM"
	# APFS clonefile: instant, and shares blocks until the VM writes. Take it with the VM stopped.
	tart clone "$VM" "$VM-$label"
	echo "snapshot $VM-$label"
	;;
restore)
	require_p7
	require_tart
	label="${2:?usage: restore LABEL}"
	tart list --quiet | grep -qx "$VM-$label" || die "no snapshot $VM-$label"
	tart delete "$VM"
	tart clone "$VM-$label" "$VM"
	echo "restored $VM from $VM-$label"
	;;
run)
	require_p7
	require_tart
	# -i: no idle sleep; -s: no system sleep on AC power. A closed lid on battery still sleeps,
	# which pauses the VM (it resumes, but a round in flight may time out).
	exec caffeinate -i -s tart run --no-graphics "$VM"
	;;
stop)
	require_p7
	require_tart
	# `tart stop` alone can cut the guest off before its page cache reaches the disk: a pi session
	# read intact while the VM ran came back after a restart missing its last turn. Shut down from
	# inside, after a sync, and wait for the VM to stop.
	tart exec "$VM" sudo sh -c 'sync && shutdown -h now' 2>/dev/null || true
	i=0
	while tart list --source local 2>/dev/null | awk -v vm="$VM" '$2 == vm {print $NF}' | grep -q running; do
		i=$((i + 1))
		[ "$i" -lt 60 ] || die "$VM did not shut down within 2 minutes"
		sleep 2
	done
	echo "stopped $VM"
	;;
bundle)
	out="${2:-$(pwd)/tauceti-worker.bundle}"
	branch=$(git -C "$(dirname "$0")/../.." rev-parse --abbrev-ref HEAD)
	git -C "$(dirname "$0")/../.." bundle create "$out" "$branch"
	echo "wrote $out ($branch); copy it into the VM with: scp $out admin@\$(tart ip $VM):"
	;;
*)
	sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'
	exit 2
	;;
esac
