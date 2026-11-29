import contextlib
import io
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import make_cues
import make_srt
import make_telop_video
import make_video
import make_voice_from_text


def make_wav_bytes(frame_count=10, sample_rate=1000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x01\x00" * frame_count)
    return buffer.getvalue()


class MakeCuesTests(unittest.TestCase):
    def test_chunk_sentence_splits_long_unpunctuated_text(self):
        chunks = make_cues.chunk_sentence("あいうえおかきくけこ", 4)

        self.assertEqual(chunks, ["あいうえ", "おかきく", "けこ"])
        self.assertTrue(all(len(chunk) <= 4 for chunk in chunks))

    def test_split_lines_splits_sentences_and_ignores_blank_lines(self):
        lines = make_cues.split_lines("  こんにちは。世界！\n\nこれはテストです。", 24)

        self.assertEqual(lines, ["こんにちは。", "世界！", "これはテストです。"])

    def test_norm_chars_normalizes_full_width_and_ignores_symbols(self):
        self.assertEqual(make_cues.norm_chars("ＡＢＣ １２３！"), list("abc123"))

    def test_interpolate_fills_missing_values(self):
        self.assertEqual(
            make_cues.interpolate([None, 2.0, None, 6.0, None]),
            [2.0, 2.0, 4.0, 6.0, 6.0],
        )
        self.assertEqual(make_cues.interpolate([None, None]), [0.0, 0.0])

    def test_align_assigns_recognized_character_times_to_cues(self):
        chars = [
            ("こ", 0.0, 0.1),
            ("ん", 0.1, 0.2),
            ("に", 0.2, 0.3),
            ("ち", 0.3, 0.4),
            ("は", 0.4, 0.5),
            ("世", 0.6, 0.8),
            ("界", 0.8, 1.0),
        ]

        cues, ratio = make_cues.align(["こんにちは。", "世界！"], chars, 1.2)

        self.assertEqual(ratio, 1.0)
        self.assertEqual([cue[2] for cue in cues], ["こんにちは。", "世界！"])
        self.assertEqual(cues[0][:2], [0.0, 0.6])
        self.assertGreaterEqual(cues[1][0], cues[0][1])
        self.assertLessEqual(cues[-1][1], 1.2)

    def test_transcribe_uses_word_timestamps_without_loading_real_model(self):
        word = SimpleNamespace(word="はい", start=0.0, end=0.4)
        segment = SimpleNamespace(end=0.4, words=[word])
        info = SimpleNamespace(duration=0.4)
        model = SimpleNamespace(transcribe=lambda *args, **kwargs: ([segment], info))
        whisper_module = SimpleNamespace(WhisperModel=lambda *args, **kwargs: model)

        with patch.dict(sys.modules, {"faster_whisper": whisper_module}):
            chars, duration = make_cues.transcribe("audio.wav", "small", "cpu")

        self.assertEqual(chars, [("は", 0.0, 0.2), ("い", 0.2, 0.4)])
        self.assertEqual(duration, 0.4)

    def test_main_writes_cues_json(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            script = root / "script.txt"
            audio = root / "audio.wav"
            output = root / "out"
            script.write_text("こんにちは。", encoding="utf-8")
            audio.touch()

            with patch.object(
                make_cues, "transcribe",
                return_value=([("こ", 0.0, 0.1), ("ん", 0.1, 0.2),
                               ("に", 0.2, 0.3), ("ち", 0.3, 0.4),
                               ("は", 0.4, 0.5)], 0.5),
            ), patch.object(
                sys, "argv",
                ["make_cues.py", "--script", str(script), "--audio", str(audio),
                 "--out", str(output)],
            ):
                make_cues.main()

            result = json.loads((output / "cues_debug.json").read_text(encoding="utf-8"))
            self.assertEqual(result["audio_duration"], 0.5)
            self.assertEqual(result["match_ratio"], 1.0)
            self.assertEqual(result["cues"][0]["text"], "こんにちは。")


class MakeSrtTests(unittest.TestCase):
    def test_srt_time_formats_milliseconds_and_clamps_negative_time(self):
        self.assertEqual(make_srt.srt_time(3661.234), "01:01:01,234")
        self.assertEqual(make_srt.srt_time(-1), "00:00:00,000")

    def test_load_cues_accepts_current_and_legacy_formats(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "cues.json"
            path.write_text(
                json.dumps({"cues": [{"start": 0, "end": 1, "text": "字幕"}]}),
                encoding="utf-8",
            )
            self.assertEqual(make_srt.load_cues(path), [(0.0, 1.0, "字幕")])

            path.write_text(
                json.dumps([{"start": 1, "end": 2, "text": "旧形式"}]),
                encoding="utf-8",
            )
            self.assertEqual(make_srt.load_cues(path), [(1.0, 2.0, "旧形式")])

    def test_load_cues_rejects_end_before_start(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "cues.json"
            path.write_text(
                json.dumps([{"start": 2, "end": 1, "text": "不正"}]),
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                make_srt.load_cues(path)

    def test_main_writes_srt_blocks(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            (output / "cues_debug.json").write_text(
                json.dumps({"cues": [{"start": 0, "end": 1.25, "text": "字幕"}]}),
                encoding="utf-8",
            )
            with patch.object(sys, "argv", ["make_srt.py", "--out", str(output)]):
                make_srt.main()

            self.assertEqual(
                (output / "telop.srt").read_text(encoding="utf-8"),
                "1\n00:00:00,000 --> 00:00:01,250\n字幕\n",
            )


class MakeVideoTests(unittest.TestCase):
    def test_build_command_uses_image_background_and_requested_resolution(self):
        command = make_video.build_command(
            "voice.wav", "background.jpg", "Example Font", 20, "1280x720"
        )

        self.assertEqual(command[0:2], ["ffmpeg", "-y"])
        self.assertIn("-loop", command)
        self.assertIn(str(Path("background.jpg").resolve()), command)
        self.assertIn(
            "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
            "subtitles=telop.srt:force_style='FontName=Example Font,FontSize=20,"
            "Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
            "BorderStyle=1,Outline=1.5,Shadow=0,Alignment=2,MarginV=40'",
            command,
        )

    def test_build_command_uses_solid_background_when_image_is_omitted(self):
        command = make_video.build_command("voice.wav", None, "Font", 16, "640x360")

        self.assertIn("color=c=0x101820:s=640x360:r=30", command)
        self.assertNotIn("-loop", command)
        self.assertIn("-map", command)
        self.assertIn("0:v:0", command)
        self.assertIn("1:a:0", command)

    def test_build_command_loops_video_background_and_uses_narration_audio(self):
        command = make_video.build_command(
            "voice.wav", "background.MP4", "Font", 16, "640x360"
        )

        self.assertIn("-stream_loop", command)
        self.assertEqual(command[command.index("-stream_loop") + 1], "-1")
        self.assertIn(str(Path("background.MP4").resolve()), command)
        self.assertNotIn("-loop", command)
        self.assertEqual(command[command.index("-map") + 1], "0:v:0")
        self.assertEqual(command[command.index("-map") + 3], "1:a:0")

    def test_main_runs_ffmpeg_from_output_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "out"
            output.mkdir()
            audio = root / "audio.wav"
            audio.touch()
            (output / "telop.srt").touch()
            process = SimpleNamespace(returncode=0)

            with patch.object(sys, "argv", ["make_video.py", "--audio", str(audio),
                                           "--out", str(output)]), patch.object(
                make_video.shutil, "which", return_value="/usr/bin/ffmpeg"
            ), patch.object(make_video.subprocess, "run", return_value=process) as run:
                make_video.main()

            self.assertEqual(run.call_args.kwargs["cwd"], output)
            self.assertIn("telop_video.mp4", run.call_args.args[0])

    def test_main_rejects_invalid_resolution(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output = root / "out"
            output.mkdir()
            audio = root / "audio.wav"
            audio.touch()
            (output / "telop.srt").touch()

            with patch.object(sys, "argv", ["make_video.py", "--audio", str(audio),
                                           "--out", str(output), "--resolution", "wide"]), \
                    patch.object(make_video.shutil, "which", return_value="/usr/bin/ffmpeg"):
                with self.assertRaises(SystemExit):
                    make_video.main()


class MakeVoiceFromTextTests(unittest.TestCase):
    def test_load_dict_ignores_comments_and_sorts_longest_first(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "dict.txt"
            path.write_text("# comment\n東京=とうきょう\n東=ひがし\n", encoding="utf-8")

            self.assertEqual(
                make_voice_from_text.load_dict(str(path)),
                [("東京", "とうきょう"), ("東", "ひがし")],
            )

    def test_apply_dict_uses_longer_replacement_before_shorter_one(self):
        pairs = [("東京", "とうきょう"), ("東", "ひがし")]

        self.assertEqual(make_voice_from_text.apply_dict("東京と東", pairs),
                         "とうきょうとひがし")

    def test_split_text_keeps_sentences_and_respects_chunk_limit(self):
        chunks = make_voice_from_text.split_text("あ。い。う。", 3)

        self.assertEqual(chunks, ["あ。", "い。", "う。"])

    def test_parse_script_maps_known_speakers_and_blank_lines(self):
        items = make_voice_from_text.parse_script("ナレーター:こんにちは\n\n未登録:本文")

        self.assertEqual(
            items,
            [(make_voice_from_text.SPEAKER_MAP["ナレーター"], "こんにちは"),
             (None, ""), (make_voice_from_text.DEFAULT_SPEAKER, "未登録:本文")],
        )

    def test_build_audio_writes_combined_wav(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "output.wav"
            items = [(make_voice_from_text.DEFAULT_SPEAKER, "こんにちは")]
            with patch.object(make_voice_from_text, "synth", return_value=make_wav_bytes()):
                make_voice_from_text.build_audio(items, "http://localhost", 1.0, 0.0,
                                                 1.0, output)

            with wave.open(str(output), "rb") as wav:
                self.assertEqual(wav.getnframes(), 10 + int(1000 * 0.35))

    def test_build_audio_rejects_empty_script(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaises(SystemExit):
                make_voice_from_text.build_audio([], "http://localhost", 1.0, 0.0,
                                                 1.0, Path(temp_dir) / "output.wav")


class MakeTelopVideoTests(unittest.TestCase):
    def test_run_invokes_named_step_with_current_python(self):
        process = SimpleNamespace(returncode=0)
        with patch.object(make_telop_video.subprocess, "run", return_value=process) as run:
            make_telop_video.run("srt", ["--out", "out"])

        command = run.call_args.args[0]
        self.assertEqual(command[0], sys.executable)
        self.assertTrue(command[1].endswith("make_srt.py"))
        self.assertEqual(command[2:], ["--out", "out"])

    def test_main_runs_remaining_steps_from_srt(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "out"

            def run_step(name, _args):
                if name == "video":
                    output.mkdir(exist_ok=True)
                    (output / "telop_video.mp4").touch()

            with patch.object(sys, "argv", ["make_telop_video.py", "--audio", "voice.wav",
                                           "--out", str(output), "--from", "srt"]), \
                    patch.object(make_telop_video, "run", side_effect=run_step) as run:
                make_telop_video.main()

            self.assertEqual([call.args[0] for call in run.call_args_list], ["srt", "video"])

    def test_main_stops_if_step_fails(self):
        with patch.object(sys, "argv", ["make_telop_video.py", "--audio", "voice.wav",
                                       "--out", "out", "--from", "video"]), \
                patch.object(make_telop_video.subprocess, "run",
                             return_value=SimpleNamespace(returncode=1)):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                make_telop_video.main()


if __name__ == "__main__":
    unittest.main()
