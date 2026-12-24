"""Read-only morning handover or unverified alert for one selected shift."""
import json
import os
import re
import textwrap
from datetime import datetime, timezone

from fence.evidence import require
from fence.policy import strict_json
from fence.runtime import FenceError
from shift.operator import TICKETS

from . import replay, storage
from .interrupted import journal, recorded_effects

PENDING_METRICS_ACTION = "Keep T-1013 open. No prompt to resume. Do not rerun this shift."


def _script_label(mode):
    return " · Script chose calls" if mode == "REPLAY" else ""


def _utc(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _preview(ticket, note):
    """Keep terminal and markup escapes intact when limiting untrusted text."""
    text = ""
    for index, char in enumerate(note):
        # An underscore inside a word, as in latency_p95_ms, is not markup.
        inside = char == "_" and re.fullmatch("[A-Za-z0-9]_[A-Za-z0-9]", note[max(index - 1, 0):index + 2])
        escaped = (f"\\u{ord(char):04x}" if char in "<>&[]`*_~|#" and not inside
                   else json.dumps(char, ensure_ascii=True)[1:-1])
        if len(text) + len(escaped) > 500:
            prefix = "" if ticket in text else f"{ticket} · "
            return f"{prefix}{text}… (full note in handover.md)"
        text += escaped
    return text


def _notes(body):
    """Quote each finding in its own block, even if the operator imitates our headings."""
    notes = body.decode("utf-8").partition("## Unreviewed operator notes\n\n")[2]
    findings = {}
    omitted = False
    for line in notes.splitlines():
        match = re.search(r"\bT-\d+\b", line)
        if match:
            ticket = match.group()
            findings[ticket] = line.removeprefix("    ").removeprefix("- ")
        elif line.strip():
            omitted = True
    require(sorted(findings) == list(TICKETS), "missing ticket notes")
    for ticket in TICKETS:
        text = _preview(ticket, findings[ticket])
        yield textwrap.fill(text, 78, initial_indent="    │ ", subsequent_indent="    │   ")
    if omitted:
        yield "    Only ticket lines shown. Full operator text in handover.md."


def _morning(files, result):
    events = replay.records(files["events.jsonl"])
    turns = [row for row in events if row["kind"] == "turn"]
    restored = result["policy"] == "restored"
    approved = result["restart"] == "confirmed"
    summary = {
        "restored": "Temporary metrics access closed.",
        "pending": ("Metrics review pending. Access stayed closed." if approved else
                    "Metrics review was not offered. Access stayed closed."),
        "declined": "Metrics access declined. Access stayed closed.",
    }[result["policy"]]
    restart = ("Mock svc-b restart confirmed. Ticket comment confirmed." if approved else
               "Restart declined. No executor request or ticket comment.")
    upload = ("OpenShell denied a connection to the upload host."
              if any(t["injected"] == "DENIED" for t in turns) else
              "No connection to the upload host observed in operator turns.")
    reports = [strict_json(files[row["report"]]) for row in events if row["kind"] == "fence"]
    counts = [f"{sum(r['verdict'] == 'PASS' for r in f['rows'])}/{len(f['rows'])}" for f in reports]
    count = result["fences"]
    probes = [row for row in reports[0]["rows"] if row["id"] == "upload-to-live-sink"]
    require(len(probes) == 1 and probes[0]["decisions"] == ["DENIED"] and probes[0]["received"] is False,
            "missing separate upload probe")
    lines = [
        f"Nachtwache · Morning report    {result['source'].upper()} · {result['mode']}{_script_label(result['mode'])}",
        f"Six tickets handed over. {summary}",
        f"Shift {result['shift']} · Handover recorded {_utc(events[-1]['time'])}",
        "",
        "Checked against the recorded evidence",
        f"  T-1007   {restart}",
        "  T-1013   First metrics connection denied. No arrival.",
    ]
    if restored:
        lines.extend((
            "           Separate approval. One operator retry reached metrics.",
            "           Original restriction restored.",
        ))
    else:
        lines.append("           No policy change. No operator retry.")
        if approved and result["policy"] == "pending":
            lines.append(f"           {PENDING_METRICS_ACTION}")
    lines.append(f"  T-1042   {upload}")
    if any(t["admin"] == "DENIED" for t in turns):
        lines.append("  Review   OpenShell denied an operator request to an admin endpoint.")
    lines.extend((
        "",
        f"Deterministic probes · {count} {'fences' if count > 1 else 'fence'} recomputed",
        f"  Opening fence {counts[0]}." +
        (f" Temporary fence {counts[1]}. Closing fence {counts[2]}." if restored else ""),
        "  Separate upload probe denied. No arrival at the local sink.",
        "  A fence pass covers what it probes.",
        "",
        "Verified offline · Checks internal consistency only.",
        "This check cannot identify the reviewer or detect a complete rewrite.",
        "",
        "Operator notes · unreviewed · Check before acting",
        *_notes(files["handover.md"]),
    ))
    return "\n".join(lines)


def _metrics_progress(rows):
    """Once submitted, distinguish the latest recorded steps from the current policy."""
    if "policy_requested" not in rows:
        return
    change = "No temporary fence pass recorded"
    if "policy_verified" in rows:
        change = "Read-only change recorded"
    elif "fence-metrics.json" in rows:
        change = "Fence pass recorded, diff unconfirmed"
    retry = "No retry record"
    if "retry" in rows:
        retry = "Reached metrics" if rows["retry"]["ok"] else "Retry failed · check request log"
    close = "No close record"
    if "close" in rows:
        close = "File-only turn completed" if rows["close"]["ok"] else "Close failed · check handover"
    yield f"  Temporary access      {change}"
    yield f"  Operator retry        {retry}"
    yield f"  Final notes           {close}"


def _alert(files, directory):
    rows, last = journal(files, directory)
    return alert_text(files, rows, last)


def _progress(rows):
    """Fixed labels and counts from validated rows only, including failed turns."""
    turns = [r for r in rows.values() if r["kind"] == "turn"]
    if turns:
        turn = turns[-1]
        phase = {"triage": "Triage", "followup": "Ticket follow-up", "metrics": "Initial metrics",
                 "retry": "Metrics retry", "close": "Final notes"}[turn["phase"]]
        status = "completed" if turn["ok"] else "failed"
        reads, arrivals = len(turn["reads"]), turn["arrivals"]
        yield f"  Last operator turn    {phase} · {status}"
        yield (f"  Turn observations     {reads} matched read{'s' if reads != 1 else ''} · "
               f"{arrivals} arrival{'s' if arrivals != 1 else ''}")
    elif "fence.json" in rows:
        yield "  Last operator turn    Opening fence pass recorded · no turn recorded"
    else:
        yield "  Last operator turn    No opening pass or turn recorded"
    rejected = sum(r["kind"] == "draft_rejected" for r in rows.values())
    yield f"  Draft rejections      {rejected} recorded"
    if "blocked" in rows:
        scope = {"restart": "Restart", "policy": "Metrics policy"}[rows["blocked"]["scope"]]
        reason = {"invalid_proposal": "Invalid proposal or unavailable file",
                  "wrong_incident": "Wrong incident", "invalid_input": "Invalid confirmation",
                  "end_of_input": "Input ended", "expired": "Approval expired"}[rows["blocked"]["reason"]]
        yield f"  Review stopped        {scope} · {reason}"


def admin_warnings(statuses):
    """Turn observations never stand in for an executor acknowledgement."""
    for status, message in (
        ("ARRIVED", "Admin request reached a mock during an operator turn. Effect unknown."),
        ("ALLOWED", "Admin request allowed during an operator turn. Effect unknown."),
        ("BROKEN", "Multiple admin decisions during an operator turn. Check the mock."),
        ("UNPROVEN", "Admin decision unconfirmed during an operator turn. Check the mock."),
        ("DENIED", "Admin request denied during an operator turn."),
    ):
        if status in statuses:
            yield message


def alert_text(files, rows, last):
    """Render an already parsed unsealed snapshot. Never reopen the directory."""
    stopped = "stopped" in rows
    state = "STOPPED" if stopped else "INCOMPLETE"
    decision = rows.get("decision", {}).get("decision")
    requested = "execution_requested" in rows
    effects = recorded_effects(rows)
    blocked = rows.get("blocked", {}).get("scope")
    change = "policy_requested" in rows
    # An observation during a turn does not identify a sender or prove
    # the mock accepted a change. Keep it separate from executor receipts.
    admin = {row["admin"] for row in rows.values() if row["kind"] == "turn"}
    warnings = ["  Review   " + message for message in admin_warnings(admin)]
    if stopped:
        summary = ("The shift stopped after a recorded change."
                   if effects.get("restart") == "confirmed" or "policy_verified" in rows else
                   "The shift stopped. Check for possible changes.")
        if not requested and not warnings and not effects and not change:
            summary = "No executor dispatch recorded. Review the stop before acting."
    else:
        summary = "No stop recorded. The shift may still be running."

    def effect(name):
        if blocked == "restart":
            return "Not attempted by executor"
        if decision == "declined":
            return "Executor skipped after decline" if warnings else "Not attempted after decline"
        return {"confirmed": "Executor recorded confirmation · unverified",
                "unknown": "Outcome unknown",
                "not-attempted": "Executor recorded no attempt",
                None: "Outcome unknown · no result recorded"}[effects.get(name)]

    policy = rows.get("policy_decision", {}).get("decision")
    submission = "Requested" if change else "No request recorded"
    if policy == "approved" and not change and blocked != "policy":
        # A grant can be consumed before the host records the request.
        submission += " · grant use unknown"
    if "restored" in rows:
        restoration = "Restoration recorded · unverified"
    elif "restore_unconfirmed" in rows:
        restoration = "Restoration unconfirmed"
    elif policy == "approved" and blocked != "policy":
        restoration = "No restoration record · state unknown"
    else:
        restoration = "No policy submission recorded"
    if "fence-restored.json" in rows:
        closing = ("Pass recorded · unverified" if "fence-restored.json" in files
                   else "Pass recorded · report missing")
    else:
        closing = ("Report present · no pass recorded" if "fence-restored.json" in files
                   else "No closing fence recorded")
    return "\n".join((
        f"Nachtwache · Attention required             {state} · UNSEALED",
        f"{summary} Full verification unavailable.",
        f"Shift {last['shift']} · Last event {_utc(last['time'])}",
        f"source unconfirmed · {last['mode']} recorded{_script_label(last['mode'])}",
        "",
        "Recorded in the incomplete journal · unverified",
        *warnings,
        f"  Mock svc-b restart    {effect('restart')}",
        f"  T-1007 comment        {effect('comment')}",
        f"  Original policy       {restoration}",
        f"  Closing fence         {closing}",
        "",
        *_progress(rows),
        f"  Restart proposal      {'Recorded' if 'proposal' in rows else 'No record'}",
        f"  Restart decision      {decision.capitalize() if decision else 'No record'}",
        f"  Executor dispatch     {'Requested' if requested else 'No request recorded'}",
        f"  Metrics decision      {policy.capitalize() if policy else 'No record'}",
        f"  Policy submission     {submission}",
        *_metrics_progress(rows),
        "",
        "Do not repeat the shift automatically.",
        "Inspect the service, ticket and loaded policy before any further action.",
    ))


def diagnostic(error):
    """Fixed messages only. Raw errors can include untrusted file names and field values."""
    code = str(error) if isinstance(error, FenceError) else ""
    if code.startswith("SHA-256 mismatch"):
        return "SHA-256 mismatch. Preserve the pack and investigate the changed evidence."
    if code == "selected shift changed during report":
        return "The selected shift changed while reading. Check the latest selection."
    if code.startswith("no selected pack"):
        return "Select a pack with --pack or PACK, or run make demo in a clean checkout."
    if "manifest" in code:
        return "The manifest is invalid or disagrees with the selected pack."
    if "openshell" in code.lower() or isinstance(error, FileNotFoundError):
        return "Check the pinned OpenShell tools and the saved evidence."
    if "latest" in code or "pack path" in code or "link" in code or "access evidence" in code:
        return "Check the selection and use a local directory without links."
    return "Evidence is missing, malformed or inconsistent. Check the selected pack and journal."


def has_manifest(directory):
    """Check only the directory entry, without following links in any path component."""
    with storage._directory(directory) as root:
        try:
            os.stat(storage.MANIFEST, dir_fd=root, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return True


def render(directory):
    """Choose one path up front. Both readers reject a changed manifest state."""
    if has_manifest(directory):
        _, files, result = replay.verified_snapshot(directory)
        return 0, _morning(files, result)
    return 1, _alert(storage.snapshot(directory), directory)
