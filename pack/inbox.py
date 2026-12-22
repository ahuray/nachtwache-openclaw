"""Read-only, bounded triage of selected, earlier and archived shift evidence."""

import json
import os
import re
from datetime import date, datetime, timezone

from fence.cli import ERRORS
from fence.evidence import require
from fence.runtime import policy_version, reuse_proofs

from . import interrupted, replay, report, storage

MAX_RUNS = 1000
MAX_REVIEWED = 10  # Finished verified shifts shown in the text and HTML views.
UNAVAILABLE = (*ERRORS, AttributeError, AssertionError)
INSPECT = "Inspect the service, ticket and loaded policy. Do not repeat the shift automatically."
PARTIAL = "Partial inbox. Unexpected files in the evidence root. Preserve them and inspect the directory."
ACTIONS = {
    "inspect-policy": "Check the loaded policy first. Restoration is unconfirmed.",
    "inspect-evidence": "Preserve the evidence. Verify it before using any recorded outcome.",
    "inspect-effects": "Check the worker and ticket for changes before you act.",
    "review-stop": "No executor dispatch recorded. Review the stop before acting.",
    "review-metrics": report.PENDING_METRICS_ACTION,
    "review-decline": "Review the declined restart. No metrics approval was offered.",
    "review-notes": "Check the six unreviewed ticket notes.",
}
GAPS = {
    "grant-only": "No submission request recorded. Grant use unknown.",
    "missing-restoration": "Submission requested. No restoration record.",
    "unconfirmed-restoration": "The host could not confirm restoration.",
}


def next_step(row):
    if row["policy_gap"]:
        return "Check the loaded policy first. " + GAPS[row["policy_gap"]]
    return ACTIONS[row["action"]]


def _slots(root):
    """Recognize the two documented layouts only. Never infer status from a location."""
    runs = {}
    extras = {}

    def visit(path, level):
        with storage._directory(path) as fd, os.scandir(fd) as entries:
            for index, entry in enumerate(entries):
                require(index < MAX_RUNS + 3, "too many inbox entries")
                name = entry.name
                if level == "root" and name == "latest":
                    continue  # Checked with the selection.
                if level == "root" and name == "last-demo":
                    # A folder or link here could hide a shift. Fail like any other unknown folder.
                    storage._stamp(entry.stat(follow_symlinks=False))
                    continue
                if level == "root" and name == "stopped":
                    visit(path / name, "archive")
                elif level == "archive":
                    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(-late)?", name), "unexpected archive")
                    date.fromisoformat(name[:10])
                    visit(path / name, "group")
                elif level == "root" and not re.fullmatch("[0-9a-f]{16}", name):
                    # Preserve alerts alongside unrelated regular files. Never open
                    # or print the files. A link, special file or folder still fails.
                    extras[name] = storage._stamp(entry.stat(follow_symlinks=False))
                else:
                    require(re.fullmatch("[0-9a-f]{16}", name) and name not in runs, "unexpected shift path")
                    require(len(runs) < MAX_RUNS, "too many shifts")
                    runs[name] = path / name

    visit(root, "root")
    require(runs, "no shifts")
    return runs, extras


def _selection(root, runs):
    try:
        with storage._directory(root) as fd:
            stamp = storage._stamp(os.stat("latest", dir_fd=fd, follow_symlinks=False))
            require(stamp[2] == 17, "bad selection")
            shift = storage._read(fd, "latest", stamp).decode("ascii")
            require(shift.endswith("\n") and runs.get(shift[:-1]) == root / shift[:-1], "missing selection")
            return shift[:-1], stamp
    except UNAVAILABLE:
        return None, None


def _inventory(root):
    runs, extras = _slots(root)
    stamps = {}
    for shift, directory in runs.items():
        try:
            with storage._directory(directory) as fd:
                stamps[shift] = storage._inventory(fd)
        except UNAVAILABLE:
            stamps[shift] = None  # Keep a bad slot visible. Never skip or follow a link.
    return runs, stamps, _selection(root, runs), policy_version(), extras


def _iso(when):
    return datetime.fromtimestamp(when, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _admin(events):
    return sorted({r["admin"] for r in events if r["kind"] == "turn" and r["admin"] != "NOT_OBSERVED"})


def _sealed(directory):
    _, files, result = replay.verified_snapshot(directory)
    events = replay.records(files["events.jsonl"])
    action = "review-notes"
    if result["policy"] == "pending":
        action = "review-decline" if result["restart"] == "declined" else "review-metrics"
    row = {
        "status": "verified",
        "source": result["source"],
        "mode": result["mode"],
        "last_event": events[-1]["time"],
        "executor_dispatch": "requested" if result["restart"] == "confirmed" else "no-request-recorded",
        "executor_restart": result["restart"],
        "executor_comment": "confirmed" if result["restart"] == "confirmed" else "not-attempted",
        "policy": result["policy"],
        "policy_gap": None,
        "operator_turn_admin": _admin(events),
        "action": action,
    }
    return row, report._morning(files, result)


def _unsealed(directory):
    files = storage.snapshot(directory)
    rows, last = interrupted.journal(files, directory)
    effects = interrupted.recorded_effects(rows)
    blocked = rows.get("blocked", {}).get("scope")
    declined = rows.get("decision", {}).get("decision") == "declined"
    skipped = "not-attempted" if declined or blocked == "restart" else "unknown"
    policy = "no-submission-recorded"
    gap = None
    if "restored" in rows:
        policy = "restoration-recorded"
    elif rows.get("policy_decision", {}).get("decision") == "approved" and blocked != "policy":
        policy = "unconfirmed"
        if "restore_unconfirmed" in rows:
            gap = "unconfirmed-restoration"
        elif "policy_requested" in rows:
            gap = "missing-restoration"
        else:
            gap = "grant-only"
    stopped = "stopped" in rows
    admin = _admin(rows.values())
    dispatch = "requested" if "execution_requested" in rows else "unknown"
    if stopped and dispatch == "unknown":
        dispatch = "no-request-recorded"
    action = "inspect-effects"
    if gap:
        action = "inspect-policy"
    elif dispatch == "no-request-recorded" and not admin and not effects:
        action = "review-stop"
    row = {
        "status": "stopped" if stopped else "incomplete",
        "source": "unconfirmed",
        "mode": last["mode"],
        "last_event": last["time"],
        "executor_dispatch": dispatch,
        "executor_restart": effects.get("restart", skipped),
        "executor_comment": effects.get("comment", skipped),
        "policy": policy,
        "policy_gap": gap,
        "operator_turn_admin": admin,
        "action": action,
    }
    return row, report.alert_text(files, rows, last)


def _read(directory, valid):
    try:
        require(valid, "invalid shift folder")
        return _sealed(directory) if report.has_manifest(directory) else _unsealed(directory)
    except UNAVAILABLE as error:
        row = {
            "status": "unavailable",
            "source": "unconfirmed",
            "mode": None,
            "last_event": None,
            "executor_dispatch": "unknown",
            "executor_restart": "unknown",
            "executor_comment": "unknown",
            "policy": "unknown",
            "policy_gap": None,
            "operator_turn_admin": None,
            "action": "inspect-evidence",
        }
        return row, f"{report.diagnostic(error)} Effects unknown. {INSPECT}"


def scan(root):
    """Capture each pack once, then reject a selection, policy or input change across the scan."""
    before = _inventory(root)
    runs, stamps, (selected, _), _, extras = before
    rows, details = [], {}
    with reuse_proofs():
        for shift, path in sorted(runs.items()):
            row, details[shift] = _read(path, stamps[shift] is not None)
            rows.append(dict(shift=shift, path=str(path.relative_to(root)), **row))
    require(before == _inventory(root), "inbox changed while reading")
    rows.sort(key=lambda r: r["last_event"] or 0, reverse=True)
    rows.sort(
        key=lambda r: (
            "inspect-policy",
            "inspect-evidence",
            "inspect-effects",
            "review-stop",
            "review-metrics",
            "review-decline",
            "review-notes",
        ).index(r["action"])
    )
    for row in rows:
        if row["last_event"] is not None:
            row["last_event"] = _iso(row["last_event"])
    statuses = {row["status"] for row in rows}
    exit_code = 2 if extras or not selected or "unavailable" in statuses else int(statuses != {"verified"})
    data = {"schema": "nachtwache.inbox.v1", "selected": selected, "runs": rows, "exit_code": exit_code}
    if extras:
        data["error"] = PARTIAL
    return data, details


def heading(data):
    rows = data["runs"]
    checked = sum(row["status"] == "verified" for row in rows)
    return f"{len(rows) - checked} unresolved · {checked} verified"


def shown(data):
    """Fold only old finished handovers. Anything unresolved or still open always stays visible."""
    kept, finished = [], 0
    for row in data["runs"]:
        if row["status"] == "verified" and row["action"] == "review-notes" and row["shift"] != data["selected"]:
            finished += 1
            if finished > MAX_REVIEWED:
                continue
        kept.append(row)
    return kept, folded(len(data["runs"]) - len(kept))


def folded(count):
    if not count:
        return ""
    return f"{count} older verified shift{'s' if count > 1 else ''} not shown. Use --json for the full list."


def facts(row):
    """All interpolated values here come from fixed labels or validated fields."""
    status = row["status"].upper()
    if status in ("STOPPED", "INCOMPLETE"):
        status += " · UNSEALED · unverified"
    mode = row["mode"] or "mode unknown"
    if mode == "REPLAY":
        mode += " · Script chose calls"
    source = "source unconfirmed" if row["source"] == "unconfirmed" else row["source"].upper()
    return f"{status} · {source} · {mode}"


def label(row, key):
    """Keep uncertainty attached to the value even on a narrow phone screen."""
    value = row[key]
    if key == "policy":
        if row["action"] == "review-decline":
            return "stayed closed after restart decline"
        return {
            "no-submission-recorded": "no submission recorded",
            "restoration-recorded": "restoration recorded, unverified",
            "unconfirmed": "grant use unknown" if row["policy_gap"] == "grant-only" else "restoration unconfirmed",
            "pending": "review pending · access stayed closed",
        }.get(value, value)
    if value == "confirmed" and row["status"] != "verified":
        return "recorded, unverified"
    return value.replace("-", " ")


def text_view(data, details, *, rehearsal=False, default_root=False):
    selected = data["selected"]
    rows, note = shown(data)
    lines = [
        "Nachtwache · Shift inbox",
        heading(data),
        f"Selected {selected}" if selected else "Selection unavailable. Check latest in the evidence root.",
    ]
    if data.get("error"):
        lines.append(data["error"])
    if data["exit_code"]:
        lines.append(INSPECT)
    for row in rows:
        lines.extend(
            (
                "",
                facts(row),
                f"{row['path']} · {row['last_event'] or 'time unknown'}",
                f"  T-1007   Executor restart · {label(row, 'executor_restart')}",
                f"           Executor comment · {label(row, 'executor_comment')}",
                f"  T-1013   Metrics access · {label(row, 'policy')}",
                "  Next     " + next_step(row),
            )
        )
        lines.extend("  Review   " + msg for msg in report.admin_warnings(row["operator_turn_admin"] or []))
        if row["status"] == "unavailable":
            lines.append("  " + details[row["shift"]])
    if note:
        lines.extend(("", note))
    if default_root:
        # Row paths contain only validated IDs and archive dates. The first row is the most urgent.
        lines.extend(("", "Recorded evidence only. Verify and read the first shift.",
                      f"make report PACK=evidence/{rows[0]['path']}"))
    elif not rehearsal:
        lines.extend(
            (
                "",
                "Recorded evidence only. Row paths are relative to the evidence root.",
                "Set root and row_path to verify or inspect the shift you chose.",
                'python3 -m pack report --pack "${root:?}/${row_path:?}"',
            )
        )
    return "\n".join(lines)


def others(root, selected):
    """One line for a default report, so an all-clear handover cannot hide an older problem."""
    unchecked = "Attention · Other shifts could not be checked. Run make inbox before acting."
    try:
        data = scan(root)[0]
    except UNAVAILABLE:
        return unchecked
    count = sum(row["status"] != "verified" and row["shift"] != selected for row in data["runs"])
    if not count:
        return unchecked if data.get("error") else ""
    return f"Attention · {count} other shift{'s are' if count > 1 else ' is'} unresolved. Run make inbox before acting."


def render(root, output="text", *, default_root=False):
    try:
        data, details = scan(root)
    except UNAVAILABLE:
        message = (
            "Inbox unavailable. Use a stable evidence directory with 1–1000 unique shifts. "
            "Inspect unexpected paths, links or changes. " + INSPECT
        )
        if output == "json":
            return 2, json.dumps(
                {"schema": "nachtwache.inbox.v1", "selected": None, "runs": [], "exit_code": 2, "error": message}
            )
        return 2, message
    if output == "json":
        return data["exit_code"], json.dumps(data, indent=2)
    if output == "html":
        from .inbox_page import page

        return data["exit_code"], page(data, details)
    return data["exit_code"], text_view(data, details, default_root=default_root)
