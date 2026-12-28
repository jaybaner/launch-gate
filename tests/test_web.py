"""The web page runs launch_gate.py itself. This checks that the samples and file rules built into it still match."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import launch_gate as lg  # noqa: E402

PAGE = (ROOT / "index.html").read_text(encoding="utf-8")


class Page(unittest.TestCase):
    def test_samples_match_the_examples(self):
        samples = json.loads(re.search(r'<script id="samples" type="application/json">(.*?)</script>', PAGE, re.S).group(1))
        self.assertEqual(set(samples), {"support-bot", "support-bot-fixed"})
        for name, files in samples.items():
            for path, text in files.items():
                self.assertEqual(text, (ROOT / "examples" / name / path).read_text(encoding="utf-8"), path)

    def test_same_folders_are_skipped(self):
        skip = re.search(r"const SKIP = new Set\(\[(.*?)\]\)", PAGE).group(1)
        self.assertEqual(set(re.findall(r"'([^']+)'", skip)), lg.SKIP_DIRS)

    def test_same_file_types_are_read(self):
        text = re.compile(re.search(r"const TEXT = /(.*?)/i", PAGE).group(1), re.I)
        for ext in lg.TEXT_EXT:
            self.assertTrue(text.search("file" + ext), ext)


if __name__ == "__main__":
    unittest.main()
