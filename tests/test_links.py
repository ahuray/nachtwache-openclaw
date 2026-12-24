"""Every relative link and heading anchor in the guides must resolve, so a reader never lands on a 404."""
import re
import unittest
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
GUIDES = [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / "plugin").rglob("*.md")]
LINK = re.compile(r"\]\(([^)\s]+)\)")


def prose(path):
    return re.sub(r"^```.*?^```$", "", path.read_text(encoding="utf-8"), flags=re.MULTILINE | re.DOTALL)


def anchors(path):
    """GitHub's rule: lower case, drop punctuation, spaces to hyphens, number the repeats."""
    seen, found = {}, set()
    for title in re.findall(r"^#{1,6} +(.+?)\s*$", prose(path), re.MULTILINE):
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
        slug = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        found.add(f"{slug}-{count}" if count else slug)
    return found


class LinkTests(unittest.TestCase):
    def test_relative_links_and_anchors_resolve(self):
        checked = 0
        for guide in GUIDES:
            for link in LINK.findall(prose(guide)):
                if re.match(r"[a-z]+:", link):
                    continue
                path, _, anchor = unquote(link).partition("#")
                target = (guide.parent / path).resolve() if path else guide
                with self.subTest(guide=str(guide.relative_to(ROOT)), link=link):
                    self.assertTrue(target.is_relative_to(ROOT) and target.exists(), "missing file")
                    if anchor and target.suffix == ".md":
                        self.assertIn(anchor, anchors(target))
                checked += 1
        self.assertGreater(checked, 100)
