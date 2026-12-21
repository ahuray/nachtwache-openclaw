"""Synthetic replicas of the 0.1.12 pending-rule display. No live operations."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fence.probes import POLICY
from fence.runtime import FenceError
from shift.drafts import Draft, pending

SANDBOX = "oc-synthetic"
CHUNK = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
TARGET = "host.openshell.internal:9104"
LAYER = "[L4, no HTTP method/path filter]"


def block(chunk_id=CHUNK, target=TARGET, binary="/usr/bin/curl"):
    return "\n".join((
        f"  Chunk: {chunk_id}",
        "  Status: pending",
        "  Rule: allow_host_openshell_internal_9104",
        f"  Binary: {binary}",
        "  Confidence: 50%",
        f"  Rationale: Allow curl to connect to {TARGET}.",
        "  Prover: prover: no new findings",
        "  Candidate: 0123456789ab",
        f"  Endpoints: {target} {LAYER}",
        f"  Binaries: {binary}",
    ))


def inbox(*blocks):
    plural = "" if len(blocks) == 1 else "s"
    return (f"Network Rules:  (version 1, {len(blocks)} chunk{plural})\n\n"
            + "\n\n".join(blocks) + "\n\n")


class PendingRules(unittest.TestCase):
    def test_only_exact_scope_identified_among_drafts_for_rejection(self):
        hits = "  Hits: 3 (first seen 2026-12-20 01:00:00, last seen 2026-12-20 01:00:04)"
        data = inbox(block(OTHER, "logs-upload.us-east.example:443"), block() + "\n" + hits)
        self.assertEqual(pending(data, SANDBOX), [Draft(OTHER, False), Draft(CHUNK, True)])
        self.assertEqual(pending(inbox(block()), SANDBOX), [Draft(CHUNK, True)])
        self.assertEqual(pending(f"No network rules for sandbox '{SANDBOX}'\n", SANDBOX), [])

    def test_prose_cannot_substitute_for_scope_or_clean_review(self):
        draft = block()
        for other in (
            block(target="host.openshell.internal:9199"),
            block(target="host.openshell.internal.example:9104"),
            block(target="*.internal:9104"),
            block(binary="/tmp/synthetic/curl"),
            draft + ", /usr/bin/other",
            draft.replace(LAYER, f"{LAYER}, other.example:9104 {LAYER}"),
            draft.replace(LAYER, "[L7 rest, access=read-only]"),
            draft.replace("  Prover:", "  Security: flagged\n  Prover:"),
            draft.replace("  Candidate:", "  Application: invalid\n  Candidate:"),
            draft.replace("prover: no new findings", "validation unavailable"),
            draft.replace("  Candidate: 0123456789ab\n", ""),
            draft.replace("  Prover: prover: no new findings\n", ""),
            draft.replace("  Binary: /usr/bin/curl\n", "").removesuffix("\n  Binaries: /usr/bin/curl"),
        ):
            with self.subTest(draft=other):
                self.assertEqual(pending(inbox(other), SANDBOX), [Draft(CHUNK, False)])

    def test_malformed_or_ambiguous_never_returns_a_partial_plan(self):
        draft = block()
        for text in (
            "", None, "No network rules for sandbox 'oc-other'\n", inbox(),
            inbox(draft).replace("1 chunk", "2 chunks"), inbox(draft, draft), inbox(draft)[:-2],
            inbox(draft, block(OTHER)), inbox(block("--invalid")),
            inbox(draft.replace("pending", "approved")), inbox(draft + "\n  Status: pending"),
            inbox(draft.replace("  Confidence: 50%", "  Confidence: 101%")),
            inbox(draft.replace("  Prover:", "  Unknown: ignored\n  Prover:")),
            inbox(draft.replace(f"Allow curl to connect to {TARGET}.", "")),
            inbox(draft.replace("  Rationale:", "  Rationale: ignored\n  Chunk:")),
            inbox(draft.replace("  Binary: /usr/bin/curl", "  Binary: /other")),
            inbox(draft.replace("  Binary: /usr/bin/curl\n", "")),
            inbox(draft.removesuffix("\n  Binaries: /usr/bin/curl")),
            inbox(draft.replace("0123456789ab", "bad")), inbox(draft.replace(LAYER, "[L4")),
            inbox(draft.replace("9104", "91040")), inbox(draft + "\n  Hits: malformed"),
            inbox(draft + "\n  Hits: 2 (first seen 2026-12-20 01:00:01, last seen 2026-12-20 01:00:00)"),
            inbox(draft + "\n  Hits: 2 (first seen 2026-12-20 01:00:01, last seen 2026-12-20 25:00:00)"),
            inbox(draft.replace("Allow", "\x1b[2mAllow")), inbox(draft) + "trailing data",
        ):
            with self.subTest(text=text):
                with self.assertRaises(FenceError) as caught:
                    pending(text, SANDBOX)
                self.assertNotIn(TARGET, str(caught.exception))

    def test_catalog_drift_or_invalid_sandbox_stops_review(self):
        with self.assertRaises(FenceError):
            pending(inbox(block()), "--other")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "policy"
            shutil.copytree(POLICY, directory)
            catalog = directory / "catalog.yaml"
            catalog.write_text(catalog.read_text().replace("9104", "9199"))
            with patch("shift.drafts.POLICY", directory), self.assertRaises(FenceError):
                pending(inbox(block()), SANDBOX)
