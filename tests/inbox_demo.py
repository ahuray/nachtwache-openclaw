"""Practice taking over an inbox and reconciling two separate interrupted mock changes."""
import argparse
import io
import shutil
import sys
import tempfile
from contextlib import ExitStack, contextmanager, redirect_stdout
from html import escape
from pathlib import Path

from examples import reconcile
from fence.evidence import require
from fence.runtime import OS, PROVER, FenceError
from mock.admin import restart_comment
from pack import inbox, interrupted, report, storage
from pack.inbox_page import page
from shift import executor, status
from tests.rehearsal import generate
from tests.report_demo import stopped_shift
from tests.test_review import ReviewFixture

EXERCISE_STYLE = """
#reconcile{padding-top:1.2rem;border-top:2px solid var(--ink);break-inside:avoid}
#reconcile strong{font-size:.87rem;color:var(--rust)}
@media print{
  article pre{line-height:1.32;padding:.6rem;font-size:8.5pt}
  #reconcile{padding-top:.55rem}#reconcile h2{margin:.25rem 0}
  #reconcile p,footer p{margin:.2rem 0}
  footer{font-size:9pt;line-height:1.3;padding-top:.4rem}footer nav{display:none}
}
"""


class _PracticeStop(KeyboardInterrupt):
    """Distinguish a scheduled interruption from an actual terminal interrupt."""


@contextmanager
def _interrupted(after_send):
    with ExitStack() as stack:
        fixture = ReviewFixture()
        fixture.prepare(stack)
        post = executor._post

        def stop(port, path, *args, **kwargs):
            if (port, path) != (9101, "/admin/comment"):
                return post(port, path, *args, **kwargs)
            if after_send:
                # Discard the real mock reply before the executor can authenticate it.
                post(port, path, *args, **kwargs)
            raise _PracticeStop

        fixture.install("shift.executor._post", side_effect=stop)
        try:
            fixture.run_review()
        except _PracticeStop:
            fixture.shift.record("stopped", error="practice interruption")
        else:
            raise FenceError("expected an interrupted comment")

        directory = fixture.shift.directory
        before = storage.snapshot(directory)
        shown, _ = report.render(directory)
        rows, _ = interrupted.journal(before, directory)
        require(shown == 1 and interrupted.recorded_effects(rows) ==
                {"restart": "confirmed", "comment": "unknown"}, "unexpected practice alert")
        expected = ["/admin/restart"] + (["/admin/comment"] if after_send else [])
        require(fixture.posts() == expected and not fixture.submitted, "unexpected practice change")
        yield fixture
        require(fixture.posts() == expected and storage.snapshot(directory) == before,
                "inspection changed a practice case")


def _inspect_stop(after_send):
    with _interrupted(after_send) as fixture:
        # Route both GETs to this case's random loopback ports. Never open the live stack.
        fixture.install("shift.status.HTTPConnection", side_effect=fixture.connection)
        worker = status._get(9112, "/status")
        ticket = status._get(9101, "/tickets/T-1007")
        comments = ticket["comments"]
        require(worker["state"] == "healthy" and ticket["id"] == "T-1007"
                and comments == ([restart_comment("svc-b")] if after_send else []),
                "unexpected mock state")
        return "present" if comments else "absent"


def capture_saved(root, sent):
    """Keep only the disposable journal and raw listener log, then close every mock."""
    with _interrupted(sent) as fixture:
        directory = root / fixture.shift.run
        shutil.copytree(fixture.shift.directory, directory)
        log = root / ("after.jsonl" if sent else "before.jsonl")
        shutil.copyfile(fixture.log, log)
    return directory, log


def saved_log_exercise():
    require(OS.is_file() and PROVER.is_file(), "prepare the pinned tools with make tools")
    lines = ["SYNTHETIC · Two stopped shifts · Simulated approvals and policy records.",
             "Both mock stacks have closed. Which listener recorded a comment request?"]
    with tempfile.TemporaryDirectory(prefix="nachtwache-listener-") as work:
        cases = [capture_saved(Path(work), sent) for sent in (False, True)]
        for label, (directory, log) in zip("AB", cases, strict=True):
            output = io.StringIO()
            with redirect_stdout(output):
                result = reconcile.main(["--pack", str(directory), "--log", str(log)])
            text = output.getvalue().strip()
            expected = "no matching entry" if label == "A" else "matching arrival"
            require(result == 1 and "STOPPED · UNSEALED" in text
                    and "T-1007 comment        Outcome unknown" in text
                    and "Restart request · matching arrival" in text
                    and "Comment request · " + expected in text, "unexpected comparison")
            lines.extend(("", text.replace(directory.name, f"[Case {label}]"), f"Comparison exit {result}"))
    lines.extend(("", "Only B recorded a comment request. A stopped before sending it.",
                  "B lost the reply. Both effects still need human review."))
    return "\n".join(lines)


def compare_stops():
    require(OS.is_file() and PROVER.is_file(), "prepare the pinned tools with make tools")
    return _inspect_stop(False), _inspect_stop(True)


def _drill(html):
    first, second = compare_stops()
    label = "Separate exercise · Two fresh mock tickets"
    question = "Would you post the comment again?"
    alert = "Two other unsealed journals each record a restart. Neither confirms the T-1007 comment."
    results = (f"Before sending · Healthy worker, fixed comment {first}.",
               f"Before confirming the reply · Healthy worker, fixed comment {second}.")
    lesson = ("Hold both actions. Inspect the worker and ticket first. A missing confirmation can hide a "
              "completed change. Both alerts remain unverified. A new change needs new approval.")
    if html:
        return (f'<section id="reconcile"><strong>{label}</strong><h2>{question}</h2><p>{alert}</p>'
                '<details><summary>Inspect the two mock tickets</summary>'
                + "".join(f"<p>{escape(line)}</p>" for line in (*results, lesson)) + "</details></section>")
    return "\n".join((label, alert, question, "", "Inspection at the time of each stop", *results, lesson))


def example(html=False, *, site=False):
    with tempfile.TemporaryDirectory(prefix="nachtwache-inbox-") as work:
        root = Path(work)
        # Each fixture gets independent, fresh mock state. No action is retried.
        with stopped_shift() as directory:
            stopped = root / directory.name
            shutil.copytree(directory, stopped)
        selected = generate(root)
        before = (storage.snapshot(stopped), storage.load(selected), (root / "latest").read_bytes())
        data, details = inbox.scan(root)
        first, second = data["runs"]
        require(data["exit_code"] == 1 and data["selected"] == selected.name
                and (first["shift"], first["status"], first["executor_restart"], first["executor_comment"], first["policy"]) ==
                (stopped.name, "stopped", "confirmed", "confirmed", "unconfirmed")
                and (second["shift"], second["status"], second["source"], second["policy"]) ==
                (selected.name, "verified", "synthetic", "restored"), "unexpected handover")
        require(before == (storage.snapshot(stopped), storage.load(selected), (root / "latest").read_bytes()),
                "inbox changed the rehearsal")
        if html or site:
            view = page(data, details, rehearsal=True)
            view = view.replace("</style>", EXERCISE_STYLE + "</style>")
            view = view.replace("</main>", _drill(True) + "</main>")
            if site:
                # Only the bundled example has these neighboring pages.
                nav = ('<nav aria-label="Continue the exercise"><a href="night-shift.html#scene-10">'
                       'Return to the handover</a> · <a href="transcript.html#setup">Run the demo</a></nav>')
                view = view.replace("<footer>", "<footer>" + nav)
        else:
            view = ("SYNTHETIC EXERCISE · Simulated approvals and policy records.\n"
                    "The latest shift passed. Should you restart the worker?\n\n"
                    + inbox.text_view(data, details, rehearsal=True)
                    + "\n\nHold the restart. A separate success cannot settle the earlier gap.\n"
                      "Expected inbox exit 1 · disposable shifts unchanged · each used fresh mock state")
            view += "\n\n" + _drill(False)
        # The two runs may finish within the same displayed second.
        return (view.replace(stopped.name, "[A · Earlier shift]")
                .replace(selected.name, "[B · Later shift · fresh state]"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--html", action="store_true", help="print the portable, synthetic exercise as HTML")
    output.add_argument("--site", action="store_true", help="include local links for the docs/inbox.html sample")
    output.add_argument("--saved-log", action="store_true", help="compare two saved logs after mock teardown")
    args = parser.parse_args()
    try:
        print(saved_log_exercise() if args.saved_log else example(args.html, site=args.site))
    except inbox.UNAVAILABLE:
        print("FAIL · Inbox exercise unavailable. Check make tools and the synthetic tests.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
