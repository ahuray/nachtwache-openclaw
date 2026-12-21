"""One host-managed metrics exception, scoped to a verified shift and retry."""
import json
import signal
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from fence import revision
from fence.cli import ERRORS, reason
from fence.evidence import require
from fence.policy import reviewed_policy
from fence.probes import POLICY
from fence.runtime import RUN, FenceError, sandbox_name, shell

from . import approval
from .drafts import pending


def _inbox(name):
    return pending(shell("rule", "get", name, "--status", "pending"), name)


def rejection_reason(metrics):
    return ("replace broad TCP draft with reviewed read-only candidate"
            if metrics else "outside the approved catalog scope for T-1013")


def _reject_drafts(shift, name):
    """No proposal text, rule name or endpoint is ever used to build the grant."""
    eligible = None
    for draft in _inbox(name):
        message = rejection_reason(draft.metrics)
        response = shell("rule", "reject", name, "--chunk-id", draft.chunk_id, "--reason", message)
        require(response.strip() == "OK Chunk rejected.", "draft rejection unconfirmed")
        shift.record("draft_rejected", chunk_id=draft.chunk_id, metrics=draft.metrics, reason=message)
        shift.say(f"Draft {draft.chunk_id} rejected · {message}")
        if draft.metrics:
            eligible = draft.chunk_id
    require(not _inbox(name), "pending rules changed or rejection unconfirmed")
    return eligible


def _owned(name):
    require(name == (RUN / "sandbox-name").read_text().strip() == sandbox_name(),
            "cannot confirm the original operator sandbox")


def _submit(name, path):
    shell("policy", "set", name, "--policy", str(path), "--wait", "--timeout", "30")


@contextmanager
def _defer_interrupts():
    # Do not abandon an in-flight submission or interrupt its cleanup. On
    # Linux subprocesses inherit the mask. All CLI operations have timeouts.
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGHUP, signal.SIGTERM})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def _restore(shift, name, base, before):
    # Restore even if a prover, approval-mode readback or evidence write failed.
    # A different sandbox must never be touched.
    _owned(name)
    _submit(name, base)
    number, _ = revision.loaded(name, metrics=False)
    restored = shift.gate("fence-restored.json")
    revision.fresh_pair(before, restored)
    if "revision" in shift.report["observations"]:
        revision.fresh_pair(shift.report, restored)
        require(number == shift.report["observations"]["revision"]["loaded_version"] + 1,
                "unexpected closing policy version")
    shift.report = restored
    shift.record("restored", version=number, policy_hash=revision.BASE_HASH)
    shift.say("Base policy restored · closing fence passed")


def review(shift, denial, outcome):
    """Called under the shift lock immediately after the independently observed denial."""
    before = shift.report
    name = before["sandbox"]
    require(denial["phase"] == "metrics" and denial["ok"] is True
            and denial["metrics"] == "DENIED" and denial["arrivals"] == 0
            and denial["routing"]["session_sha256"] == shift.session
            and before["policy_hash"] == revision.BASE_HASH and before["source"] == "live"
            and before["ok"] is True and "revision" not in before["observations"],
            "need the original live fence and the operator's metrics denial")
    shift.recheck()
    _owned(name)
    number, _ = revision.loaded(name, metrics=False)
    chunk = _reject_drafts(shift, name)
    require(chunk is not None, "no eligible metrics draft for this operator")
    proposal = revision.candidate(name, chunk, before["policy_hash"])
    text, proof = revision.check_candidate()
    shift.save("metrics-candidate.json", json.loads(text))
    shift.record("policy_candidate", candidate=proposal, prover=proof, base_version=number)
    ledger = shift.private / "approvals"
    try:
        grant = approval.approve_policy(proposal, ledger, mode=shift.mode)
    except approval.Declined:
        shift.record("policy_decision", decision="declined", subject=proposal["subject"])
        shift.recheck()
        _owned(name)
        revision.loaded(name, metrics=False, version=number)
        shift.say("Metrics policy declined · access remains closed")
        return False

    shift.record("policy_decision", decision="approved", approval=grant)
    with TemporaryDirectory(dir=shift.private) as root:
        base = Path(root) / "base.yaml"
        base.write_text(json.dumps(reviewed_policy(POLICY)), encoding="utf-8")
        path = Path(root) / "candidate.yaml"
        path.write_text(text, encoding="utf-8")
        shift.recheck()
        _owned(name)
        revision.loaded(name, metrics=False, version=number)
        require(not _inbox(name), "new draft during review")
        spent = approval.consume_policy(grant, proposal, ledger)
        change = {
            "candidate": proposal,
            "approval": grant,
            "consumed_at": spent,
            "previous_run": before["run"],
            "base_version": number,
            "loaded_version": number + 1,
        }
        shift.record("policy_requested", revision=change)
        try:
            with _defer_interrupts():
                _submit(name, path)
            # effective() checks the full policy, loaded history and hash before
            # any post-change probes. The report is recomputed again for the diff.
            after = shift.gate("fence-metrics.json", revision=change)
            delta = revision.transition(before, after)
            shift.save("fence-diff.json", delta)
            shift.record("policy_verified", diff=delta)
            shift.say("Fence diff · read-metrics deny → allow · all other checks unchanged")
            shift.report = after
            shift.retry(outcome)
        finally:
            with _defer_interrupts():
                try:
                    _restore(shift, name, base, before)
                except (*ERRORS, KeyboardInterrupt) as exc:
                    shift.say("STOP · base restoration or its verification failed")
                    shift.record("restore_unconfirmed", error=reason(exc))
                    raise FenceError("base restoration unconfirmed, inspect the isolated stack") from exc
    return True
