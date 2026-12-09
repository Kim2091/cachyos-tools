#!/usr/bin/env bash
# Filesystem matrix for Batch Name Edit (PLAN §6.4, Tier D). Run by the USER, never by the
# implementer. Usage:
#   tests/fsmatrix/run.sh --dry-run [probe|e2e]   show every privileged command, run nothing
#   tests/fsmatrix/run.sh probe                   primitive measurements (M0, about a minute)
#   tests/fsmatrix/run.sh e2e                     full end-to-end suite on every mount (M6)
#
# Runs as your normal user. It calls sudo itself only for: modprobe ntfs3, losetup, mount,
# umount, chown of a fresh mount root, sysctl vm.drop_caches=2, and (e2e, ext4 only)
# chattr +i / -i on one test file it created. Every privileged command is
# printed before it runs. It only touches sparse image files and mount points it creates under
# ~/.cache/batch-name-edit-tests/fsmatrix/, and unmounts/detaches everything on exit or Ctrl-C.
set -Eeuo pipefail

DRY=0
if [[ ${1:-} == --dry-run ]]; then DRY=1; shift; fi
PHASE=${1:-}
case "$PHASE" in probe|e2e) ;; *) sed -n '2,12p' "$0"; exit 1 ;; esac
if [[ $(id -u) == 0 ]]; then echo "Run this as your normal user, not root." >&2; exit 1; fi

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
WORK=$HOME/.cache/batch-name-edit-tests/fsmatrix
MARK=$WORK/.created-by-batch-name-edit-fsmatrix
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
OUT=$HERE/results/$STAMP
LOG=$OUT/run.log
PROBE=$HERE/probe.py
ME_UID=$(id -u); ME_GID=$(id -g)

# --- safety: the work directory must be ours ------------------------------------------------
if [[ -e $WORK && ! -e $MARK ]]; then
    if [[ -n $(ls -A "$WORK" 2>/dev/null) ]]; then
        echo "Refusing: $WORK exists, is not empty and was not created by this script." >&2
        exit 1
    fi
fi
if [[ $DRY == 0 ]]; then
    mkdir -p "$WORK" "$OUT"
    touch "$MARK"
    if findmnt -rno TARGET | grep -q "^$WORK/"; then
        echo "Refusing: something is still mounted under $WORK (an earlier run was interrupted)." >&2
        echo "Unmount it first:  findmnt -rno TARGET | grep '^$WORK/'" >&2
        exit 1
    fi
else
    LOG=/dev/null
fi

# All progress output goes to stderr so it can never end up inside a captured value.
log() { echo "$*" | tee -a "$LOG" >&2; }
priv() {
    log "+ sudo $*"
    if [[ $DRY == 0 ]]; then sudo "$@" 2>&1 | tee -a "$LOG" >&2; return "${PIPESTATUS[0]}"; fi
}
user() {
    log "  $*"
    if [[ $DRY == 0 ]]; then "$@" >>"$LOG" 2>&1; fi
}

LOOPS=(); MOUNTS=()
cleanup() {
    set +e
    local i
    for (( i=${#MOUNTS[@]}-1; i>=0; i-- )); do
        if findmnt -rno TARGET "${MOUNTS[$i]}" >/dev/null 2>&1; then priv umount "${MOUNTS[$i]}"; fi
    done
    for l in "${LOOPS[@]}"; do priv losetup -d "$l"; done
    if [[ $DRY == 0 && -d $OUT ]]; then
        ln -sfn "$STAMP" "$HERE/results/latest"
        python3 "$HERE/summarize.py" "$OUT" >/dev/null 2>&1 || true
        echo
        echo "Results: $OUT/summary.md"
        echo "Tell Claude the $PHASE run is done."
    fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

notmeasured() { log "NOT MEASURED: $1 ($2)"; [[ $DRY == 1 ]] || printf '{"label":"%s","not_measured":"%s"}\n' "$1" "$2" >"$OUT/$1.json"; }

# make_image NAME SIZE MKFS-COMMAND... : sparse image file, formatted without root. Sets IMG.
# (Globals instead of $(...) so that LOOPS/MOUNTS bookkeeping never happens in a subshell.)
make_image() {
    local name=$1 size=$2; shift 2
    IMG=$WORK/$name.img
    user rm -f "$IMG"
    user truncate -s "$size" "$IMG"
    user "$@" "$IMG"
}

attach() {  # attach IMG : sets DEV and records it for cleanup
    local img=$1
    log "+ sudo losetup --find --show $img"
    if [[ $DRY == 1 ]]; then DEV=/dev/loopX; return; fi
    DEV=$(sudo losetup --find --show "$img")
    LOOPS+=("$DEV")
    log "  -> $DEV"
}

# do_mount TYPE DEV MNT [OPTIONS]
do_mount() {
    local type=$1 dev=$2 mnt=$3 opts=${4:-}
    user mkdir -p "$mnt"
    if [[ -n $opts ]]; then priv mount -t "$type" -o "$opts" "$dev" "$mnt"; else priv mount -t "$type" "$dev" "$mnt"; fi
    MOUNTS+=("$mnt")
}
fat_opts() { echo "uid=$ME_UID,gid=$ME_GID,fmask=0022,dmask=0022"; }
own_root() { priv chown "$ME_UID:$ME_GID" "$1"; }
do_umount() { priv umount "$1"; }

# measure LABEL DIR : probe + inode stability across drop_caches and remount
measure() {
    local label=$1 dir=$2
    user mkdir -p "$dir"
    log "== $label: $dir"
    user python3 "$PROBE" measure "$dir" --label "$label" --out "$OUT/$label.json"
}
stability() {  # stability LABEL DIR TYPE DEV MNT [OPTS]
    local label=$1 dir=$2 type=$3 dev=$4 mnt=$5 opts=${6:-}
    user python3 "$PROBE" keep "$dir" --out "$OUT/$label.keep.json"
    priv sysctl -q vm.drop_caches=2
    user python3 "$PROBE" recheck "$dir" --state "$OUT/$label.keep.json" --out "$OUT/$label.dropcaches.json"
    do_umount "$mnt"
    if [[ -n $opts ]]; then priv mount -t "$type" -o "$opts" "$dev" "$mnt"; else priv mount -t "$type" "$dev" "$mnt"; fi
    user python3 "$PROBE" recheck "$dir" --state "$OUT/$label.keep.json" --cleanup --out "$OUT/$label.remount.json"
}

have() { command -v "$1" >/dev/null 2>&1; }

if [[ $DRY == 0 ]]; then
    log "Batch Name Edit filesystem probe, $STAMP, kernel $(uname -r)"
    log "sudo will ask for your password once."
    sudo -v
fi

run_probe() {
    # ---- ext4 ---------------------------------------------------------------------------------
    if have mkfs.ext4; then
        make_image ext4 256M mkfs.ext4 -q -F; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-ext4
        do_mount ext4 "$dev" "$m"; own_root "$m"
        measure ext4 "$m/probe"; stability ext4 "$m/probe" ext4 "$dev" "$m"
        do_umount "$m"
        make_image ext4cf 256M mkfs.ext4 -q -F -O casefold; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-ext4cf
        do_mount ext4 "$dev" "$m"; own_root "$m"
        user mkdir -p "$m/cf"; user chattr +F "$m/cf"
        measure ext4-casefold "$m/cf/probe-parent"
        do_umount "$m"
    else notmeasured ext4 "mkfs.ext4 missing"; fi

    # ---- xfs ------------------------------------------------------------------------------------
    if have mkfs.xfs; then
        make_image xfs 512M mkfs.xfs -q -f; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-xfs
        do_mount xfs "$dev" "$m"; own_root "$m"
        measure xfs "$m/probe"; stability xfs "$m/probe" xfs "$dev" "$m"
        do_umount "$m"
    else notmeasured xfs "mkfs.xfs missing"; fi

    # ---- f2fs -----------------------------------------------------------------------------------
    if have mkfs.f2fs; then
        make_image f2fs 256M mkfs.f2fs -q -f; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-f2fs
        do_mount f2fs "$dev" "$m"; own_root "$m"
        measure f2fs "$m/probe"; stability f2fs "$m/probe" f2fs "$dev" "$m"
        do_umount "$m"
    else notmeasured f2fs "mkfs.f2fs missing"; fi

    # ---- btrfs (two subvolumes) -----------------------------------------------------------------
    if have mkfs.btrfs; then
        make_image btrfs 512M mkfs.btrfs -q -f; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-btrfs
        do_mount btrfs "$dev" "$m"; own_root "$m"
        user btrfs subvolume create "$m/sv1"; user btrfs subvolume create "$m/sv2"
        measure btrfs-sv1 "$m/sv1/probe"; measure btrfs-sv2 "$m/sv2/probe"
        stability btrfs "$m/sv1/probe" btrfs "$dev" "$m"
        do_umount "$m"
    else notmeasured btrfs "mkfs.btrfs missing"; fi

    # ---- vfat: two different images at the same mount point (volume identity) -------------------
    if have mkfs.vfat; then
        make_image vfatA 128M mkfs.vfat -F 32 -n BNEA; a=$IMG
        make_image vfatB 128M mkfs.vfat -F 32 -n BNEB; b=$IMG
        m=$WORK/mnt-vfat
        attach "$a"; da=$DEV; do_mount vfat "$da" "$m" "$(fat_opts)"
        measure vfat-A "$m/probe"; stability vfat "$m/probe" vfat "$da" "$m" "$(fat_opts)"
        do_umount "$m"
        attach "$b"; db=$DEV; do_mount vfat "$db" "$m" "$(fat_opts)"
        measure vfat-B "$m/probe"
        do_umount "$m"
    else notmeasured vfat "mkfs.vfat missing (dosfstools)"; fi

    # ---- exfat ----------------------------------------------------------------------------------
    if have mkfs.exfat; then
        make_image exfat 128M mkfs.exfat; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-exfat
        do_mount exfat "$dev" "$m" "$(fat_opts)"
        measure exfat "$m/probe"; stability exfat "$m/probe" exfat "$dev" "$m" "$(fat_opts)"
        do_umount "$m"
    else notmeasured exfat "mkfs.exfat missing (exfatprogs)"; fi

    # ---- ntfs3 (kernel driver) ------------------------------------------------------------------
    if have mkfs.ntfs || have mkntfs; then
        mk=$(command -v mkfs.ntfs || command -v mkntfs)
        make_image ntfs 128M "$mk" -q -F -f; img=$IMG
        priv modprobe ntfs3
        attach "$img"; dev=$DEV; m=$WORK/mnt-ntfs3
        do_mount ntfs3 "$dev" "$m" "$(fat_opts)"
        measure ntfs3 "$m/probe"; stability ntfs3 "$m/probe" ntfs3 "$dev" "$m" "$(fat_opts)"
        do_umount "$m"
    else notmeasured ntfs3 "mkfs.ntfs missing (package ntfsprogs on CachyOS)"; fi

}

# ---- e2e (M6): the CLI end to end on every allowlisted filesystem -------------------------------
# suite LABEL ROOT PHASE : run tests/fsmatrix/e2e_suite.py for one phase as your user
suite() {
    local label=$1 root=$2 phase=$3
    local home=$WORK/home-$label
    log "== e2e $label: $phase"
    if [[ $DRY == 1 ]]; then return 0; fi
    mkdir -p "$home"
    local rc=0
    env HOME="$home" XDG_STATE_HOME="$home/.local/state" XDG_CONFIG_HOME="$home/.config" \
        XDG_DATA_HOME="$home/.local/share" BNE_FSM_ROOT="$root" BNE_FSM_LABEL="$label" BNE_FSM_PHASE="$phase" \
        BNE_FSM_STATE="$WORK/state-$label.json" PYTHONDONTWRITEBYTECODE=1 \
        python3 -m pytest -q -p no:cacheprovider "$HERE/e2e_suite.py" --junitxml="$OUT/$label.e2e-$phase.xml" \
        >>"$LOG" 2>&1 || rc=$?
    printf '{"label":"%s","phase":"%s","exit":%d}\n' "$label" "$phase" "$rc" >"$OUT/$label.e2e-$phase.json"
    if [[ $rc != 0 ]]; then log "   FAILED (exit $rc): see $LOG"; FAILED=$((FAILED + 1)); fi
}
remount() {  # remount TYPE DEV MNT [OPTS]
    local type=$1 dev=$2 mnt=$3 opts=${4:-}
    do_umount "$mnt"
    if [[ -n $opts ]]; then priv mount -t "$type" -o "$opts" "$dev" "$mnt"; else priv mount -t "$type" "$dev" "$mnt"; fi
}
standard() {  # standard LABEL ROOT TYPE DEV MNT [OPTS] : main + remount phases
    local label=$1 root=$2 type=$3 dev=$4 mnt=$5 opts=${6:-}
    user mkdir -p "$root"
    suite "$label" "$root" main
    suite "$label" "$root" prep-remount
    remount "$type" "$dev" "$mnt" "$opts"
    suite "$label" "$root" post-remount
}

run_e2e() {
    FAILED=0
    if have mkfs.ext4; then
        make_image ext4 256M mkfs.ext4 -q -F; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-ext4
        do_mount ext4 "$dev" "$m"; own_root "$m"
        standard ext4 "$m/e2e" ext4 "$dev" "$m"
        suite ext4 "$m/e2e" immutable-setup
        priv chattr +i "$m/e2e/immutable/b"
        suite ext4 "$m/e2e" immutable-check
        priv chattr -i "$m/e2e/immutable/b"
        do_umount "$m"
        make_image ext4cf 256M mkfs.ext4 -q -F -O casefold; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-ext4cf
        do_mount ext4 "$dev" "$m"; own_root "$m"
        user mkdir -p "$m/cf"; user chattr +F "$m/cf"
        standard ext4-casefold "$m/cf/e2e" ext4 "$dev" "$m"
        do_umount "$m"
    else notmeasured ext4 "mkfs.ext4 missing"; fi
    if have mkfs.xfs; then
        make_image xfs 512M mkfs.xfs -q -f; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-xfs
        do_mount xfs "$dev" "$m"; own_root "$m"
        standard xfs "$m/e2e" xfs "$dev" "$m"
        do_umount "$m"
    fi
    if have mkfs.f2fs; then
        make_image f2fs 256M mkfs.f2fs -q -f; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-f2fs
        do_mount f2fs "$dev" "$m"; own_root "$m"
        standard f2fs "$m/e2e" f2fs "$dev" "$m"
        do_umount "$m"
    fi
    if have mkfs.btrfs; then
        make_image btrfs 512M mkfs.btrfs -q -f; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-btrfs
        do_mount btrfs "$dev" "$m"; own_root "$m"
        user btrfs subvolume create "$m/sv1"
        standard btrfs "$m/sv1/e2e" btrfs "$dev" "$m"
        do_umount "$m"
    fi
    if have mkfs.vfat; then
        make_image vfatA 128M mkfs.vfat -F 32 -n BNEA; a=$IMG
        make_image vfatB 128M mkfs.vfat -F 32 -n BNEB; b=$IMG
        m=$WORK/mnt-vfat
        attach "$a"; da=$DEV; attach "$b"; db=$DEV
        do_mount vfat "$da" "$m" "$(fat_opts)"
        standard vfat-A "$m/e2e" vfat "$da" "$m" "$(fat_opts)"
        suite vfat-A "$m/e2e" prep-wrongvol
        do_umount "$m"; priv mount -t vfat -o "$(fat_opts)" "$db" "$m"
        user mkdir -p "$m/e2e"
        suite vfat-A "$m/e2e" post-wrongvol
        do_umount "$m"; priv mount -t vfat -o "$(fat_opts)" "$da" "$m"
        suite vfat-A "$m/e2e" post-rightvol
        do_umount "$m"
    fi
    if have mkfs.exfat; then
        make_image exfat 128M mkfs.exfat; img=$IMG
        attach "$img"; dev=$DEV; m=$WORK/mnt-exfat
        do_mount exfat "$dev" "$m" "$(fat_opts)"
        standard exfat "$m/e2e" exfat "$dev" "$m" "$(fat_opts)"
        do_umount "$m"
    fi
    if have mkfs.ntfs || have mkntfs; then
        mk=$(command -v mkfs.ntfs || command -v mkntfs)
        make_image ntfs 128M "$mk" -q -F -f; img=$IMG
        priv modprobe ntfs3
        attach "$img"; dev=$DEV; m=$WORK/mnt-ntfs3
        do_mount ntfs3 "$dev" "$m" "$(fat_opts)"
        standard ntfs3 "$m/e2e" ntfs3 "$dev" "$m" "$(fat_opts)"
        do_umount "$m"
    fi
    log "e2e finished: $FAILED phase(s) failed."
}

if [[ $PHASE == probe ]]; then
    run_probe
    log "Probe finished."
else
    run_e2e
fi
