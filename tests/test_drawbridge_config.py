import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "drawbridge"


class DrawbridgeConfigTest(unittest.TestCase):
    def _read(self, config, command):
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / ".claude" / "drawbridge.local.md"
            path.parent.mkdir()
            path.write_text(config, encoding="utf-8")
            return subprocess.run(
                ["bash", "-c", f'source "$1"; {command}', "_", str(PLUGIN / "scripts" / "lib.sh")],
                cwd=home,
                env={**os.environ, "HOME": home},
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()

    def test_the_readme_example_works(self):
        readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
        example = re.search(r"```yaml\n(---\n.*?---\n)```", readme, re.S).group(1)
        # Another target than the default, so a fallback cannot pass for a parsed value.
        example, found = re.subn(r"(default_target:\s*)\w+(\s*#)", r"\1grok\2", example)
        self.assertEqual(found, 1, "the README example has no comment after default_target")

        self.assertEqual(self._read(example, "db_default_target"), "grok")

    def test_comments_and_quotes(self):
        cases = {
            "false   # keep the brief as is": "false",
            "# nothing set": "",
            '"a # b"  # quoted': "a # b",
            "'single'": "single",
            "'O'Brien # x' # a quote inside": "O'Brien # x",
            "https://example.com/#top": "https://example.com/#top",
        }
        for raw, expected in cases.items():
            with self.subTest(raw):
                got = self._read(f"---\nkey: {raw}\n---\n", 'db_config_get "$(db_config_path)" key')
                self.assertEqual(got, expected)


if __name__ == "__main__":
    unittest.main()
