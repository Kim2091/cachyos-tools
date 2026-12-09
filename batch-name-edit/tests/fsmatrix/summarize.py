#!/usr/bin/env python3
"""Build summary.md (filesystem x measurement) from one results directory of run.sh / probe.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def load(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def yn(v):
    return "pass" if v is True else ("FAIL" if v is False else ("-" if v is None else str(v)))


def _e2e_rows(out: Path) -> list[str]:
    import xml.etree.ElementTree as ET
    rows = []
    for p in sorted(out.glob("*.e2e-*.json")):
        d = load(p)
        if not d:
            continue
        tests = "-"
        x = out / (p.name[:-5] + ".xml")
        if x.exists():
            try:
                root = ET.parse(x).getroot()
                suite = root if root.tag == "testsuite" else root.find("testsuite")
                n, f, e, s = (int(suite.get(k, 0)) for k in ("tests", "failures", "errors", "skipped"))
                tests = f"{n - s} run, {f + e} failed"
            except (ET.ParseError, AttributeError, ValueError):
                tests = "unreadable"
        rows.append(f"| {d['label']} | {d['phase']} | {'pass' if d['exit'] == 0 else 'FAIL (exit %d)' % d['exit']} | {tests} |")
    return rows


def main(outdir: str) -> int:
    out = Path(outdir).resolve()
    rows = []
    for p in sorted(out.glob("*.json")):
        if any(p.name.endswith(s) for s in (".keep.json", ".dropcaches.json", ".remount.json")) or ".e2e-" in p.name:
            continue
        d = load(p)
        if not d:
            continue
        label = d.get("label") or p.stem
        if "not_measured" in d:
            rows.append([label, "not measured: " + d["not_measured"]] + [""] * 8)
            continue
        m1 = d["m1_noreplace_existing"]
        m1_ok = all(v.get("pass") for v in m1.values() if "pass" in v)
        m1_detail = ", ".join(f"{k}={v.get('errno', v.get('skipped'))}" for k, v in m1.items())
        case = d["m3_case"]
        case_rule = "insensitive" if case["insensitive_lookup"] else "sensitive"
        names = d["m5_names"]
        altered = [k for k, v in names.items() if v.get("created") and not v.get("stored_exact")]
        rejected = [f"{k}({v.get('errno')})" for k, v in names.items() if not v.get("created")]
        base = label.split("-")[0] if label.startswith(("vfat", "btrfs")) else label
        drop = load(out / f"{base}.dropcaches.json")
        rem = load(out / f"{base}.remount.json")
        stab = "-"
        if drop or rem:
            stab = f"dropcaches={yn(drop and drop['inode_stable'])} remount={yn(rem and rem['inode_stable'])}"
        rows.append([
            label,
            d["mount"]["fstype"] if d.get("mount") else "?",
            f"{yn(m1_ok)} ({m1_detail})",
            yn(d["m2_free_name"]["pass"]),
            f"{case_rule}, flags {case['getflags']}, direct case-only rename {case['direct_case_only_rename']}",
            stab,
            f"name_max={d['name_max_pathconf']}; rejected: {', '.join(rejected) or 'none'}; altered: {', '.join(altered) or 'none'}",
            yn(d["m6_dir_fsync"]["pass"]),
            f"uuid={d['m7_volume']['uuid']} fsid={d['m7_volume']['fsid']}",
        ])
    head = ["label", "fstype", "1 no-replace onto existing", "2 free name", "3 case",
            "4 inode stability", "5 names", "6 dir fsync", "7 volume id"]
    lines = ["# Filesystem probe summary", "", f"Results directory: `{out.name}`", "",
             "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        lines.append("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |")
    e2e = _e2e_rows(out)
    if e2e:
        lines += ["", "## End-to-end (M6)", "", "| label | phase | result | tests |", "|---|---|---|---|"]
        lines += e2e
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
