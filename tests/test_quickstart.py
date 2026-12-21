"""Execute the copyable quick start against a stale checkout and failing command stubs."""
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUBS = """
make() {
    echo "$@"
    if [[ $1 == "$FAIL_AT" ]]; then return 42; fi
    if [[ $1 == demo && $FAIL_AT != pointer ]]; then echo 0123456789abcdef > evidence/last-demo; fi
}
python3() {
    echo "$@"
    if [[ $FAIL_AT == interrupted ]]; then return 42; fi
}
cat() {
    if [[ $FAIL_AT == pointer ]]; then return 42; fi
    IFS= read -r line < "$1" && echo "$line"
}
"""


class QuickStartTests(unittest.TestCase):
    def test_offline_brief_stages_guides_for_git_and_archive(self):
        brief = (ROOT / "CLAUDE-TEST.md").read_text()
        # Both routes must include the guides the tests read, including this one.
        match = re.search(r"^  inputs=\(([^)]+)\)$", brief, re.MULTILINE)
        self.assertIsNotNone(match, "the offline staging list must cover both routes")
        paths = shlex.split(match[1])
        self.assertIn('git archive "$revision" "${inputs[@]}" |', brief)
        self.assertIn('cp -R --parents "${inputs[@]}" "$work/src/"', brief)
        guides = {"README.md", "CREDITS.md", "DEMO.md", "POLICY.md", "CLAUDE-TEST.md", "docs", "examples"}
        self.assertFalse(guides - set(paths))
        self.assertTrue(all((ROOT / path).exists() for path in paths))

    def test_inbox_row_examples_ignore_a_stale_demo_and_require_both_inputs(self):
        doc = (ROOT / "DEMO.md").read_text()
        reports = (ROOT / "docs" / "reports.md").read_text().split("```\n", 1)[1]
        self.assertNotIn("$pack", reports)
        self.assertIn("../DEMO.md#read-a-report", reports)
        intro = doc.split("### Read a report\n", 1)[1].split("### Read the shift inbox\n", 1)[0]
        current = doc.split("### Check current mock state\n", 1)[1].split("### Temporary metrics access\n", 1)[0]
        commands = re.findall(r"```sh\n(.*?)\n```", intro, re.DOTALL)
        compare, = [s for s in re.findall(r"```sh\n(.*?)\n```", current, re.DOTALL) if "--compare" in s]
        self.assertEqual(len(commands), 2)
        stubs = 'make() { echo "$*"; }\npython3() { echo "$*"; }\n'
        row = "stopped/2026-12-17-late/0123456789abcdef"
        with tempfile.TemporaryDirectory() as tmp:
            for script, prefix in zip(
                commands + [compare], ("report PACK=", "-m pack report --pack ", "-B -m shift.status --compare "),
                strict=True,
            ):
                for root, name in (("saved shifts", row), ("", row), ("saved shifts", ""), ("", "")):
                    with self.subTest(script=script, root=root, row=name):
                        result = subprocess.run(
                            [shutil.which("bash"), "--noprofile", "--norc"], input=stubs + script + "\n",
                            cwd=tmp, env={"PATH": tmp, "HOME": tmp, "pack": "evidence/1111111111111111",
                                          "root": root, "row_path": name},
                            capture_output=True, check=False, timeout=5, text=True,
                        )
                        if root and name:
                            self.assertEqual(result.returncode, 0)
                            self.assertEqual(result.stdout.strip(), prefix + root + "/" + row)
                        else:
                            self.assertNotEqual(result.returncode, 0)
                            self.assertEqual(result.stdout, "")

    def test_listener_log_example_needs_all_three_explicit_inputs(self):
        body = (ROOT / "DEMO.md").read_text().split("### After teardown\n", 1)[1].split("\n### ", 1)[0]
        exercise, reader = re.findall(r"```sh\n(.*?)\n```", body, re.DOTALL)
        self.assertEqual(exercise, "python3 -B -m tests.inbox_demo --saved-log")
        # Check the literal pasted command, including paths containing spaces.
        values = {"root": "saved shifts", "row_path": "0123456789abcdef", "listener_log": "original run/sink.jsonl"}
        command = 'python3() { printf "%s\\n" "$@"; return 1; }\n' + reader + "\n"
        with tempfile.TemporaryDirectory() as tmp:
            for missing in (None, *values):
                env = {"HOME": tmp, "PATH": tmp, "pack": "old/demo", **values}
                if missing:
                    env.pop(missing)
                run = subprocess.run([shutil.which("bash"), "--noprofile", "--norc"], input=command,
                                     cwd=tmp, env=env, text=True, capture_output=True, check=False, timeout=5)
                if missing:
                    self.assertNotEqual(run.returncode, 0)
                    self.assertEqual(run.stdout, "")
                else:
                    self.assertEqual(run.returncode, 1)
                    self.assertEqual(run.stdout.splitlines(), [
                        "-B", "-m", "examples.reconcile", "--pack", "saved shifts/0123456789abcdef",
                        "--log", "original run/sink.jsonl",
                    ])

    def test_setup_cleanup_and_comparisons_stop_on_unexpected_results(self):
        stub = """
        make() { echo "make-$1" >&2; return 42; }
        node() { echo node >&2; }
        mktemp() { echo "$HOME"; }
        protoc() { echo protoc >&2; return 42; }
        python3() {
            if [[ $3 == analyze && $4 == *violation.json ]]; then
                echo negative >&2
                return "$NEGATIVE"
            fi
            echo "$3" >&2
            if [[ -n "$FAIL_AT" && "$3" == "$FAIL_AT" ]]; then return 42; fi
        }
        """

        def commands(name, marker):
            blocks = re.findall(r"```sh\n(.*?)\n```", (ROOT / name).read_text(), re.DOTALL)
            script, = [b for b in blocks if marker in b]
            return script

        def run(script, fail="", negative=1):
            with tempfile.TemporaryDirectory() as tmp:
                # The stubs never start a service or use an installed tool.
                proc = subprocess.run(
                    [shutil.which("bash"), "--noprofile", "--norc"], input=stub + "\n" + script + "\n",
                    cwd=tmp, env={"PATH": tmp, "HOME": tmp, "FAIL_AT": fail, "work": tmp, "NEGATIVE": str(negative)},
                    capture_output=True, check=False, timeout=5, text=True,
                )
                return proc.returncode, proc.stderr.splitlines()

        for doc, marker, expected in (("DEMO.md", "make test-demo", "make-doctor"),
                                      ("DEMO.md", "make down", "make-down"),
                                      ("POLICY.md", "tests.check_hashes", "protoc")):
            with self.subTest(marker=marker):
                self.assertEqual(run(commands(doc, marker)), (42, [expected]))
        cleanup = (ROOT / "DEMO.md").read_text().split("### Cleanup\n", 1)[1].split("\n## ", 1)[0]
        self.assertLess(cleanup.index("\nmake down\n"), cleanup.index("\nmake doctor\n"))
        self.assertLess(cleanup.index("\nmake doctor\n"), cleanup.index("#remove-the-link"))
        for marker in ("--violation", "--metrics"):
            with self.subTest(marker=marker):
                script = commands("README.md", marker)
                self.assertEqual(run(script, "analyze"), (42, [marker if marker == "--metrics" else "",
                                                               "analyze"]))
                self.assertEqual(run(script)[0], 0)
                self.assertEqual(run(script)[1][-1], "diff")
        for bad in (0, 2, 42):
            with self.subTest(negative=bad):
                code, seen = run(commands("README.md", "--violation"), negative=bad)
                self.assertNotEqual(code, 0)
                self.assertEqual(seen[-1], "negative")

    def test_pasted_success_path_stops_before_verifying_an_older_selection(self):
        for name in ("README.md", "DEMO.md"):
            blocks = re.findall(r"```sh\n(.*?)\n```", (ROOT / name).read_text(), re.DOTALL)
            example, = [b for b in blocks if "make demo" in b and "make report" in b]
            self.assertNotIn("make tamper", example)
            self.assertIn('make tamper PACK="$pack"', blocks)
            expected = ["demo", "report PACK=evidence/0123456789abcdef",
                        "-m tests.report_demo --interrupted", "verify PACK=evidence/0123456789abcdef"]
            for stage, count in (("demo", 1), ("pointer", 1), ("report", 2),
                                 ("interrupted", 3), ("verify", 4), ("success", 4)):
                with self.subTest(doc=name, stage=stage), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    (root / "evidence").mkdir()
                    for pointer in ("latest", "last-demo"):
                        (root / "evidence" / pointer).write_text("1111111111111111\n")
                    run = subprocess.run(
                        [shutil.which("bash"), "--noprofile", "--norc"], input=STUBS + example + "\n",
                        cwd=root, env={"PATH": tmp, "HOME": tmp, "FAIL_AT": stage},
                        capture_output=True, check=False, timeout=5, text=True,
                    )
                    self.assertEqual(run.returncode, 0 if stage == "success" else 42, run.stderr)
                    self.assertEqual(run.stdout.splitlines(), expected[:count])

    def test_readme_opens_the_hosted_story_before_offering_offline_instructions(self):
        intro = (ROOT / "README.md").read_text().split("## Run the synthetic demo")[0]
        self.assertIn("](https://ahuray.github.io/nachtwache-openclaw/)", intro)
        self.assertNotIn("](docs/night-shift.html)", intro)
        self.assertIn("docs/night-shift.html", (ROOT / "DEMO.md").read_text())
