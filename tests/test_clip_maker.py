"""Smoke test of the clip-maker scripts on stand-ins for ffmpeg, whisper, uv and Pillow.

/bin/bash on purpose: on macOS it is 3.2, where an empty array under `set -u` is an error.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "plugins" / "clip-maker" / "scripts"

FFPROBE = """#!/bin/bash
echo '{"streams": [{"width": 1080, "height": 1920, "r_frame_rate": "1/1"}]}'
"""
# Decoder (last argument "-"): one black frame. Encoder: writes the clip from what it was fed.
# Both fail on demand; the encoder also fails, like the real one, on "-map 1:a" without sound.
# LONG_AUDIO: a sparse file over the 25 MB limit of the API.
FFMPEG = """#!/bin/bash
for last; do :; done
if [[ "$last" == -version ]]; then echo "ffmpeg version 0"; exit 0; fi
if [[ "$last" == - ]]; then head -c $((1080 * 1920 * 3)) /dev/zero; exit "${DECODER_FAILS:-0}"; fi
[[ -n "${LONG_AUDIO:-}" && "$last" == *.wav ]] && exec dd if=/dev/zero of="$last" bs=1 count=1 seek=26214401 2>/dev/null
case " $* " in *" rawvideo "*) frames="$(head -c 100 | tr -d '\0'; cat >/dev/null)" ;; esac
[[ -n "${SILENT_CLIP:-}" && " $* " == *" 1:a "* ]] && exit 1
if [[ -n "${ENCODER_FAILS:-}" ]]; then echo half > "$last"; exit 1; fi
echo "made from ${frames:-a file}" > "$last"
"""
WHISPER = """#!/bin/bash
while [[ $# -gt 0 ]]; do
  case "$1" in --output_dir) out="$2" ;; --initial_prompt) prompt="$2" ;; esac
  shift
done
printf '{"segments": [{"start": 0, "end": 1, "text": " hi %s"}]}' "${prompt:-}" > "$out/audio.json"
"""
# `uv pip install` without a venv fails; `uv tool install` puts a command on PATH;
# `uv run --no-project --with Pillow <command>` is where Pillow can be imported.
UV = """#!/bin/bash
echo "uv $*" >> "$LOG"
case "$1 $2" in
  "pip install") echo "error: No virtual environment found" >&2; exit 2 ;;
  "tool install")
    name="${3#openai-}"
    printf '#!/bin/sh\\n' > "$BIN/$name"; chmod +x "$BIN/$name" ;;
  "tool dir") echo "$BIN" ;;
  "run --no-project") shift 4; PYTHONPATH="$PILLOW" exec "$@" ;;
esac
"""
# The frame becomes the text drawn on it, so the clip shows what was drawn.
PIL = """
class _Img:
    text = ""
    def tobytes(self):
        return self.text.encode()
class _Draw:
    def __init__(self, img):
        self.img = img
    def textbbox(self, *a, **k):
        return (0, 0, 10, 10)
    multiline_textbbox = textbbox
    def multiline_text(self, xy, text, **k):
        self.img.text = text
class Image:
    frombytes = staticmethod(lambda *a: _Img())
class ImageDraw:
    Draw = _Draw
class ImageFont:
    truetype = staticmethod(lambda *a: None)
    load_default = staticmethod(lambda: None)
"""


class ClipMakerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "log"
        for folder, text in (("pillow", PIL), ("no-pillow", "raise ImportError\n")):
            (self.root / folder / "PIL").mkdir(parents=True)
            (self.root / folder / "PIL" / "__init__.py").write_text(text, encoding="utf-8")
        self._stub("python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        # Nothing else is on PATH: a yt-dlp or whisper of the host would change the outcome.
        for tool in "cat chmod dd head mkdir mktemp mv rm stat tr".split():
            (self.bin / tool).symlink_to(shutil.which(tool))
        self._stub("ffmpeg", FFMPEG)
        self._stub("ffprobe", FFPROBE)

    def _stub(self, name, text):
        path = self.bin / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def _run(self, script, *args, pillow=True, **env):
        base = {
            "HOME": str(self.root),
            "PATH": str(self.bin),
            "BIN": str(self.bin),
            "LOG": str(self.log),
            "PILLOW": str(self.root / "pillow"),
            "PYTHONPATH": str(self.root / ("pillow" if pillow else "no-pillow")),
        }
        return subprocess.run(
            ["/bin/bash", str(SCRIPTS / script), *map(str, args)],
            capture_output=True,
            text=True,
            cwd=self.root,
            env={**base, **env},
        )

    def _burn(self, **env):
        clips = self.root / "clips"
        clips.mkdir()
        clip = clips / "clip_01.mp4"
        clip.write_text("the cut clip", encoding="utf-8")
        moments = self.root / "moments.json"
        moments.write_text(json.dumps([{"start": 10, "end": 11}]), encoding="utf-8")
        transcript = self.root / "transcript.json"
        transcript.write_text(json.dumps([{"start": 10, "end": 11, "text": "привет"}]), encoding="utf-8")
        result = self._run("burn-subtitles.sh", moments, transcript, clips, **env)
        self.assertEqual([p.name for p in clips.iterdir()], ["clip_01.mp4"], result.stderr)
        return result, clip.read_text(encoding="utf-8").strip()

    def test_burns_subtitles(self):
        result, clip = self._burn()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(clip, "made from привет")

    def test_burns_subtitles_with_pillow_from_uv(self):
        self._stub("uv", UV)
        result, clip = self._burn(pillow=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(clip, "made from привет")

    def test_burns_subtitles_into_a_clip_without_sound(self):
        result, clip = self._burn(SILENT_CLIP="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(clip, "made from привет")

    def test_a_failed_encoder_leaves_the_clip_as_it_was(self):
        result, clip = self._burn(ENCODER_FAILS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Clip 1: ffmpeg failed", result.stderr)
        self.assertEqual(clip, "the cut clip")

    def test_a_failed_decoder_leaves_the_clip_as_it_was(self):
        result, clip = self._burn(DECODER_FAILS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Clip 1: ffmpeg failed", result.stderr)
        self.assertEqual(clip, "the cut clip")

    def _transcribe(self, *args, **env):
        self._stub("whisper", WHISPER)
        out = self.root / "out"
        out.mkdir()
        for name in ("audio.wav", "audio.mp3", "audio.json"):
            (out / name).write_text("mine", encoding="utf-8")
        result = self._run("transcribe.sh", self.root / "My.talk.mp4", out, *args, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("audio.wav", "audio.mp3", "audio.json"):
            self.assertEqual((out / name).read_text(encoding="utf-8"), "mine")
        return json.loads((out / "My.talk_transcript.json").read_text(encoding="utf-8"))

    def test_transcribes_without_a_prompt_and_keeps_the_users_audio(self):
        self.assertEqual(self._transcribe(), [{"start": 0, "end": 1, "text": "hi"}])

    def test_passes_the_prompt_to_whisper(self):
        self.assertEqual(self._transcribe("--prompt", "Kotlin, CI")[0]["text"], "hi Kotlin, CI")

    def test_creates_the_output_folder(self):
        self._stub("whisper", WHISPER)
        out = self.root / "new" / "folder"
        result = self._run("transcribe.sh", self.root / "talk.mp4", out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p.name for p in out.iterdir()], ["talk_transcript.json"])

    def test_accepts_names_that_start_with_a_dash(self):
        self._stub("whisper", WHISPER)
        result = self._run("transcribe.sh", "-talk.mp4", "-out")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "-out" / "-talk_transcript.json").is_file())

    def test_api_transcription(self):
        self._stub("curl", """#!/bin/bash
printf '%s\\n' "$@" > "$LOG"
echo '{"segments": [{"start": 0, "end": 1, "text": " hi"}]}'
""")
        # Without a prompt, and long enough to go through an intermediate mp3.
        segments = self._transcribe("--api", OPENAI_API_KEY="k", LONG_AUDIO="1")
        self.assertEqual(segments, [{"start": 0, "end": 1, "text": "hi"}])
        sent = self.log.read_text(encoding="utf-8")
        self.assertIn("/audio.mp3\n", sent)
        self.assertNotIn("prompt=", sent)

        # A prompt that starts with @ is text, not a file for curl to upload.
        result = self._run(
            "transcribe.sh", "talk.mp4", "api", "--api", "--prompt", "@ivan", OPENAI_API_KEY="k"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--form-string\nprompt=@ivan\n", self.log.read_text(encoding="utf-8"))

    def test_an_api_error_keeps_the_earlier_transcript(self):
        self._stub("curl", """#!/bin/bash
echo '{"error": {"message": "quota"}}'
""")
        earlier = self.root / "talk_transcript.json"
        earlier.write_text("[1]", encoding="utf-8")
        result = self._run("transcribe.sh", "talk.mp4", ".", "--api", OPENAI_API_KEY="k")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Whisper API error: quota", result.stderr)
        self.assertEqual(earlier.read_text(encoding="utf-8"), "[1]")

    def test_installs_through_uv_without_a_venv(self):
        self._stub("uv", UV)
        result = self._run("install-deps.sh", pillow=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        log = self.log.read_text(encoding="utf-8")
        self.assertIn("uv tool install openai-whisper\n", log)
        self.assertIn("uv tool install yt-dlp\n", log)
        self.assertIn("uv run --no-project --with Pillow python3", log)

    def test_a_tool_that_did_not_reach_path_is_an_error(self):
        self._stub("uv", UV)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        result = self._run("install-deps.sh", BIN=str(elsewhere))
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"add {elsewhere} to PATH", result.stdout)


if __name__ == "__main__":
    unittest.main()
