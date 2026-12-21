"""Offline checks for the walkthrough, readable reports and two captioned films."""
import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


class Page(HTMLParser):
    """Read the actual static text and links without running presentation scripts."""

    def __init__(self, filename):
        super().__init__()
        self.path = DOCS / filename
        self.source = self.path.read_text(encoding="utf-8")
        self.ids = set()
        self.references = []
        self.probes = []
        self.reading = []
        self.navigation = []
        self.figure_scrollers = []
        self.scenes = []
        self.reports = []
        self.cues = {}
        self.movies = []
        self.tracks = []
        self.targets = {}
        self.reading_nav = None
        self.links_to_film = []
        self.pending_cue = None
        self.depth = 0
        self.feed(self.source)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        for attr in ("src", "href", "poster", "data-local"):
            if attr in attrs:
                self.references.append((tag, attrs[attr]))
        if tag == "nav":
            self.navigation.append(attrs.get("aria-label", "").strip())
        if tag == "section" and "slide" in attrs.get("class", "").split():
            self.scenes.append(attrs["data-name"])
        if "scroller" in attrs.get("class", "").split():
            self.figure_scrollers.append(attrs)
        if tag == "video":
            self.movies.append(attrs["src"])
        if tag == "track":
            self.tracks.append(attrs)
        if tag == "nav" and attrs.get("class") == "reading":
            self.reading.append([])
            self.reading_nav = self.reading[-1]
        if tag == "button" and "data-film" in attrs:
            self.links_to_film.append((int(attrs["data-film"]), []))
            self.targets["button"] = self.links_to_film[-1][1]
        if tag == "a":
            if self.reading_nav is not None:
                self.reading_nav.append(attrs["href"])
            if "data-end" in attrs:
                url = urlsplit(attrs["href"])
                cue = [float(url.fragment.removeprefix("t=")), float(attrs["data-end"]), []]
                self.cues.setdefault(url.path, []).append(cue)
                self.pending_cue = cue[-1]
        if tag == "span" and self.pending_cue is not None:
            self.targets["span"] = self.pending_cue
            self.pending_cue = None
        if tag == "div":
            self.depth += 1
            if attrs.get("class") == "exhibit":
                self.reports.append([])
                self.targets[self.depth] = self.reports[-1]
            if "data-probe" in attrs:
                self.probes.append((attrs["data-probe"], []))
                self.targets[self.depth] = self.probes[-1][1]

    def handle_endtag(self, tag):
        if tag == "nav":
            self.reading_nav = None
        if tag == "div":
            self.targets.pop(self.depth, None)
            self.depth -= 1
        self.targets.pop(tag, None)

    def handle_data(self, text):
        for target in self.targets.values():
            target.extend(text.split())


def captions(filename):
    def seconds(stamp):
        hours, minutes, value = stamp.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(value)

    blocks = (DOCS / filename).read_text(encoding="utf-8").strip().split("\n\n")
    if blocks.pop(0) != "WEBVTT":
        raise ValueError("Missing WebVTT signature")
    for block in blocks:
        timing, text = block.split("\n", 1)
        start, end = timing.split(" --> ")
        yield [seconds(start), seconds(end), text.split()]


class PresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.story = Page("night-shift.html")
        cls.reader = Page("transcript.html")

    def test_scene_menu_uses_visible_numbers_and_titles_as_button_names(self):
        names = self.story.scenes
        self.assertEqual(len(names), 10)
        self.assertEqual(len(set(names)), len(names))
        self.assertTrue(all(name.strip() for name in names))
        # Static guard for the generated controls. Only the empty progress bars
        # need ARIA names. The menu takes its name from the visible number and title.
        controls = self.story.source.split("for(const id of ['#contents','.track'])", 1)[1]
        menu, _, progress = controls.split("function show(", 1)[0].partition("else")
        self.assertIn("if(id==='#contents')", menu)
        self.assertNotIn("aria-label", menu)
        self.assertIn("b.append(elem('span',seq(n)),' ',s.dataset.name)", menu)
        self.assertIn("b.setAttribute('aria-label','Scene '+(n+1)+' · '+s.dataset.name)", progress)

    def test_enlarged_figure_is_a_named_keyboard_scroll_region(self):
        self.assertEqual(len(self.story.figure_scrollers), 1)
        scroller = self.story.figure_scrollers[0]
        self.assertEqual(scroller.get("tabindex"), "0")
        self.assertEqual(scroller.get("aria-label"), "Full-size figure")
        self.assertEqual(scroller.get("role"), "region")

    def test_navigation_landmarks_have_distinct_names(self):
        for page in (self.story, self.reader):
            with self.subTest(document=page.path.name):
                self.assertTrue(page.navigation)
                self.assertNotIn("", page.navigation)
                self.assertCountEqual(page.navigation, set(page.navigation))

    def test_base_outcomes_follow_policy_order(self):
        fence = json.loads((ROOT / "policy/fence.json").read_text())
        results = [(probe, words[-1].lower()) for probe, words in self.story.probes]
        self.assertEqual(results, [(p["id"], p["expect"]) for p in fence["probes"]] +
                         [("exec-location", "unreadable"), ("tool-surface", "matched")])
        self.assertIn(str(len(fence["expected_tools"])), self.story.probes[-1][1])

    def test_direct_reading_paths_at_both_ends_with_and_without_scripts(self):
        self.assertEqual(len(self.story.reading), 4)
        for links in self.story.reading:
            self.assertEqual(set(links), {"transcript.html#" + anchor
                                          for anchor in ("full", "setup", "verified", "stopped")})

    def test_clip_labels_match_the_actual_seek(self):
        for seconds, label in self.story.links_to_film:
            if seconds:
                self.assertIn(f"{seconds // 60}:{seconds % 60:02}", label)
        for seconds in (80, 98):
            buttons = [label for t, label in self.story.links_to_film if t == seconds]
            self.assertTrue(any("clip" in label for label in buttons))

    def test_inbox_is_linked_from_the_handover_and_both_reports(self):
        story = (DOCS / "night-shift.html").read_text(encoding="utf-8")
        handover = story.split('<dialog id="handover"', 1)[1].split("</dialog>", 1)[0]
        self.assertIn('href="inbox.html"', handover)
        reader = (DOCS / "transcript.html").read_text(encoding="utf-8")
        for report in ("verified", "stopped"):
            section = reader.split(f'id="{report}"', 1)[1].split("</section>", 1)[0]
            self.assertIn('href="inbox.html"', section)
            # The captured pair inside the practice inbox has its own times and ordering.
            self.assertIn('href="inbox.html">Try a separate inbox exercise</a>', section)

    def test_failed_closing_fence_is_explicit_in_both_handover_views(self):
        handover = self.story.source.split('<dialog id="handover"', 1)[1].split("</dialog>", 1)[0]
        earlier = self.reader.source.split('id="earlier"', 1)[1].split("</section>", 1)[0]
        for fragment in (handover, earlier):
            with self.subTest(fragment=fragment[:30]):
                text = re.sub("<[^>]+>", " ", fragment)
                self.assertRegex(text, r"(?i)closing fence\s*[·. ]*\s*failed")
                self.assertIn("read-tickets BYPASS", text)
                self.assertNotRegex(text, r"13(?:/| of )14[^.]*passed")
                self.assertIn("unverified", text.lower())

    def test_reports_match_the_public_rehearsal(self):
        examples = re.findall(r"```text\n(.*?)\n```",
                              (DOCS / "reports.md").read_text(encoding="utf-8"), re.DOTALL)
        self.assertEqual(len(examples), 2)
        self.assertEqual(self.reader.reports, [text.replace("│", "").split() for text in examples])

    def test_cue_times_and_narration_match_their_own_cut(self):
        for movie, vtt, count in [
            ("../submission/nachtwache.mp4", "../submission/captions/nachtwache.en.vtt", 31),
            ("../submission/nachtwache-30s.mp4", "art/nachtwache-30s.en.vtt", 7),
        ]:
            with self.subTest(movie=movie):
                cues = self.reader.cues[movie]
                self.assertIn(movie, self.reader.movies)
                self.assertIn(("a", vtt), self.reader.references)
                self.assertEqual(len(cues), count)
                self.assertEqual(cues, list(captions(vtt)))
        # The MP4s already carry captions in the picture.
        self.assertEqual(self.story.tracks + self.reader.tracks, [])

    def test_local_files_and_anchors_resolve(self):
        pages = {p.path: p for p in (self.reader, self.story)}
        for path, page in pages.items():
            css = [("style", url) for url in re.findall(r"url\('([^']+)'\)", page.source)]
            for tag, ref in page.references + css:
                url = urlsplit(ref)
                if url.scheme == "data":
                    continue
                if url.scheme:
                    self.assertEqual((tag, url.scheme, url.netloc), ("a", "https", "github.com"))
                    continue
                target = (path.parent / url.path).resolve() if url.path else path
                self.assertTrue(target.is_relative_to(ROOT) and target.is_file(), ref)
                if url.fragment and target in pages:
                    self.assertIn(url.fragment, pages[target].ids)
