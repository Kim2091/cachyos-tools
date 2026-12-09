#!/usr/bin/env python3
"""Standalone filesystem probe (PLAN §5.5 measurements 1-7). ctypes only, no app code.

Usage:
  probe.py measure DIR [--label NAME] [--out FILE]   run measurements in an EMPTY directory DIR
  probe.py keep DIR [--out FILE]                      create two entries and record their inodes
  probe.py recheck DIR --state FILE [--cleanup] [--out FILE]
                                                     after a remount / cache drop: inode stability

DIR must be an empty directory the caller created for this purpose; the probe creates and
cleans up only its own entries inside it (names start with "bne-probe-").
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
import sys
import time

libc = ctypes.CDLL("libc.so.6", use_errno=True)
libc.renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
libc.ioctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p]
RENAME_NOREPLACE = 1
FS_IOC_GETFLAGS = (2 << 30) | (ctypes.sizeof(ctypes.c_long) << 16) | (ord("f") << 8) | 1
FS_CASEFOLD_FL = 0x40000000
P = b"bne-probe-"


def names(dfd):
    """All entry names as bytes. Rewind first: os.listdir(fd) continues from the fd's offset."""
    os.lseek(dfd, 0, os.SEEK_SET)
    return [os.fsencode(n) for n in os.listdir(dfd)]


def rn(dfd, a, b):
    r = libc.renameat2(dfd, a, dfd, b, RENAME_NOREPLACE)
    return 0 if r == 0 else ctypes.get_errno()


def write(dfd, name, data=b""):
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644, dir_fd=dfd)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def read(dfd, name):
    fd = os.open(name, os.O_RDONLY, dir_fd=dfd)
    try:
        return os.read(fd, 1 << 16)
    finally:
        os.close(fd)


def sig(dfd, name):
    st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
    return [st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns]


def cleanup(dfd):
    for b in names(dfd):
        if not b.startswith(P):
            continue
        st = os.stat(b, dir_fd=dfd, follow_symlinks=False)
        if (st.st_mode & 0o170000) == 0o040000:
            sub = os.open(b, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
            try:
                for inner in names(sub):
                    os.unlink(inner, dir_fd=sub)
            finally:
                os.close(sub)
            os.rmdir(b, dir_fd=dfd)
        else:
            os.unlink(b, dir_fd=dfd)


class _Statx(ctypes.Structure):
    _fields_ = [("mask", ctypes.c_uint32), ("_pad", ctypes.c_uint8 * 132),
                ("dev_major", ctypes.c_uint32), ("dev_minor", ctypes.c_uint32),
                ("mnt_id", ctypes.c_uint64), ("_tail", ctypes.c_uint8 * 104)]


libc.statx.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(_Statx)]
assert ctypes.sizeof(_Statx) == 256


def mnt_id_of(path):
    buf = _Statx()
    # AT_SYMLINK_NOFOLLOW | AT_NO_AUTOMOUNT, STATX_MNT_ID
    if libc.statx(-100, os.fsencode(path), 0x100 | 0x800, 0x1000, ctypes.byref(buf)) != 0:
        raise OSError(ctypes.get_errno(), "statx")
    return buf.mnt_id if buf.mask & 0x1000 else None


def mount_info(path):
    """Match the path's mount by statx mount id (st_dev does not match mountinfo on btrfs subvolumes)."""
    mid = mnt_id_of(path)
    with open("/proc/self/mountinfo", "rb") as f:
        for line in f:
            parts = line.decode("utf-8", "surrogateescape").split()
            if int(parts[0]) != mid:
                continue
            sep = parts.index("-")
            mnt = parts[4].encode().decode("unicode_escape")
            return {"mount_id": mid, "majmin": parts[2], "root": parts[3],
                    "mountpoint": mnt, "fstype": parts[sep + 1], "source": parts[sep + 2],
                    "options": parts[5] + "," + parts[sep + 3]}
    return None


def find_uuid(source):
    if not source.startswith("/dev/"):
        return None
    try:
        real = os.path.realpath(source)
        for link in os.listdir("/dev/disk/by-uuid"):
            if os.path.realpath(os.path.join("/dev/disk/by-uuid", link)) == real:
                return link
    except OSError:
        return None
    return None


def measure(d, label):
    res = {"label": label, "dir": d, "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if any(n.startswith(P) for n in names(dfd)):
            cleanup(dfd)
        mi = mount_info(d)
        res["mount"] = mi
        sv = os.fstatvfs(dfd)
        res["fsid"] = f"{sv.f_fsid:016x}"
        res["name_max_pathconf"] = os.fpathconf(dfd, "PC_NAME_MAX")

        # 1. NOREPLACE onto existing file / dir / second hard link / symlink.
        m1 = {}
        write(dfd, P + b"src", b"SOURCE")
        write(dfd, P + b"tgt-file", b"TARGET")
        os.mkdir(P + b"tgt-dir", dir_fd=dfd)
        write(dfd, P + b"tgt-dir/inner", b"KEEP")
        try:
            os.link(P + b"src", P + b"tgt-link", src_dir_fd=dfd, dst_dir_fd=dfd)
            have_links = True
        except OSError as e:
            have_links = False
            m1["hardlink"] = {"skipped": errno.errorcode.get(e.errno, str(e.errno))}
        try:
            os.symlink(b"nowhere", P + b"tgt-sym", dir_fd=dfd)
            have_sym = True
        except OSError as e:
            have_sym = False
            m1["symlink"] = {"skipped": errno.errorcode.get(e.errno, str(e.errno))}
        targets = [("file", P + b"tgt-file"), ("dir", P + b"tgt-dir")]
        if have_links:
            targets.append(("hardlink", P + b"tgt-link"))
        if have_sym:
            targets.append(("symlink", P + b"tgt-sym"))
        for kind, t in targets:
            before = sig(dfd, t)
            e = rn(dfd, P + b"src", t)
            after = sig(dfd, t)
            ok = e == errno.EEXIST and before == after and read(dfd, P + b"src") == b"SOURCE"
            if kind == "file":
                ok = ok and read(dfd, t) == b"TARGET"
            if kind == "dir":
                ok = ok and read(dfd, t + b"/inner") == b"KEEP"
            m1[kind] = {"errno": errno.errorcode.get(e, str(e)) if e else "OK(0)", "target_intact": before == after, "pass": ok}
        res["m1_noreplace_existing"] = m1

        # 2. Onto a free name.
        e = rn(dfd, P + b"src", P + b"moved")
        gone = not os.path.lexists(os.path.join(d, os.fsdecode(P + b"src")))
        res["m2_free_name"] = {"errno": errno.errorcode.get(e, "OK(0)") if e else "OK(0)",
                               "old_gone": gone, "pass": e == 0 and gone and read(dfd, P + b"moved") == b"SOURCE"}

        # 3. Case rule.
        write(dfd, P + b"Case.txt")
        try:
            st_swapped = os.stat(P + b"cASE.TXT", dir_fd=dfd, follow_symlinks=False)
            insensitive = st_swapped.st_ino == os.stat(P + b"Case.txt", dir_fd=dfd, follow_symlinks=False).st_ino
        except FileNotFoundError:
            insensitive = False
        flags = ctypes.c_long(0)
        r = libc.ioctl(dfd, FS_IOC_GETFLAGS, ctypes.byref(flags))
        res["m3_case"] = {
            "insensitive_lookup": insensitive,
            "getflags": "unsupported:" + errno.errorcode.get(ctypes.get_errno(), "?") if r else f"0x{flags.value & 0xffffffff:08x}",
            "casefold_flag": (not r) and bool(flags.value & FS_CASEFOLD_FL),
        }
        # case-only rename through NOREPLACE directly (expected EEXIST on folding fs)
        e = rn(dfd, P + b"Case.txt", P + b"CASE.txt")
        res["m3_case"]["direct_case_only_rename"] = errno.errorcode.get(e, "OK(0)") if e else "OK(0)"
        listing = sorted(n for n in names(dfd) if n.lower().startswith(P + b"case"))
        res["m3_case"]["listing_after"] = [n.decode("utf-8", "backslashreplace") for n in listing]

        # 4. Inode numbers (recheck after remount / drop caches is a second phase).
        res["m4_inodes"] = {"file": os.stat(P + b"moved", dir_fd=dfd).st_ino,
                            "dir": os.stat(P + b"tgt-dir", dir_fd=dfd).st_ino,
                            "same_after_reopen": os.stat(P + b"moved", dir_fd=dfd).st_ino == os.stat(P + b"moved", dir_fd=dfd).st_ino}

        # 5. Name alteration.
        m5 = {}
        cases = {
            "trailing_dot": P + b"dot.",
            "trailing_space": P + b"space ",
            "reserved_CON": P + b"CON",
            "colon": P + b"a:b",
            "backslash": P + b"a\\b",
            "question": P + b"q?",
            "len255_bytes": P + b"x" * (255 - len(P)),
            "len256_bytes": P + b"y" * (256 - len(P)),
            "len255_chars_multibyte": P + ("é" * (255 - len(P))).encode(),
            "nfd": P + "é".encode(),
        }
        for k, name in cases.items():
            try:
                write(dfd, name)
                stored_exact = name in set(names(dfd))
                m5[k] = {"created": True, "stored_exact": stored_exact}
                try:
                    os.unlink(name, dir_fd=dfd)
                except OSError:
                    pass
            except OSError as e:
                m5[k] = {"created": False, "errno": errno.errorcode.get(e.errno, str(e.errno))}
        res["m5_names"] = m5

        # 6. fsync on a directory fd.
        try:
            os.fsync(dfd)
            res["m6_dir_fsync"] = {"pass": True}
        except OSError as e:
            res["m6_dir_fsync"] = {"pass": False, "errno": errno.errorcode.get(e.errno, str(e.errno))}

        # 7. Volume identity.
        res["m7_volume"] = {"uuid": find_uuid(mi["source"]) if mi else None, "fsid": res["fsid"],
                            "source": mi["source"] if mi else None}
    finally:
        try:
            cleanup(dfd)
        finally:
            os.close(dfd)
    res["state_for_recheck"] = {}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["measure", "keep", "recheck"])
    ap.add_argument("dir")
    ap.add_argument("--label", default="")
    ap.add_argument("--out")
    ap.add_argument("--state")
    ap.add_argument("--cleanup", action="store_true", help="recheck: remove the kept entries afterwards")
    a = ap.parse_args()
    if a.phase == "measure":
        out = measure(a.dir, a.label)
    elif a.phase == "keep":
        # create two entries that survive until recheck, record their inode numbers
        dfd = os.open(a.dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        write(dfd, P + b"keep-file", b"K")
        os.mkdir(P + b"keep-dir", dir_fd=dfd)
        os.fsync(dfd)
        out = {"file": os.stat(P + b"keep-file", dir_fd=dfd).st_ino,
               "dir": os.stat(P + b"keep-dir", dir_fd=dfd).st_ino,
               "fsid": f"{os.fstatvfs(dfd).f_fsid:016x}", "mount": mount_info(a.dir)}
        os.close(dfd)
    else:
        with open(a.state) as f:
            st = json.load(f)
        dfd = os.open(a.dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            now = {"file": os.stat(P + b"keep-file", dir_fd=dfd).st_ino,
                   "dir": os.stat(P + b"keep-dir", dir_fd=dfd).st_ino,
                   "fsid": f"{os.fstatvfs(dfd).f_fsid:016x}"}
        finally:
            if a.cleanup:
                cleanup(dfd)
            os.close(dfd)
        out = {"before": st, "after": now,
               "inode_stable": st["file"] == now["file"] and st["dir"] == now["dir"],
               "fsid_stable": st["fsid"] == now["fsid"]}
    text = json.dumps(out, indent=2, default=str)
    if a.out:
        with open(a.out, "w") as f:
            f.write(text + "\n")
    print(text)


if __name__ == "__main__":
    sys.exit(main())
