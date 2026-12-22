"""Unit tests for shared delivery audio encoding and single-pass compression."""
from __future__ import annotations

import math
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from content_builder.core.audio_encoding import (
    ensure_delivery_mp3,
    is_delivery_mp3_compliant,
    probe_audio_info,
    transcode_to_delivery_mp3,
)
from content_builder.zh.integrated_chinese.tasks.narration_audio import Task4DExplanationNarrator


def _write_sine_wav(path: Path, *, sample_rate: int = 44100, channels: int = 2, duration: float = 0.8) -> None:
    frames = int(sample_rate * duration)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        data = bytearray()
        for i in range(frames):
            sample = int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            for _ in range(channels):
                data.extend(struct.pack("<h", sample))
        wf.writeframes(bytes(data))


class AudioEncodingTests(unittest.TestCase):
    def test_transcode_and_idempotent_ensure_delivery_mp3(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_wav = root / "src.wav"
            out_mp3 = root / "out.mp3"
            _write_sine_wav(src_wav, sample_rate=44100, channels=2, duration=0.8)

            info = transcode_to_delivery_mp3(src_wav, out_mp3)
            self.assertGreater(info["duration"], 0.7)
            ok, checked = is_delivery_mp3_compliant(out_mp3)
            self.assertTrue(ok, checked)
            self.assertEqual(checked["codec_name"], "mp3")
            self.assertEqual(checked["sample_rate"], 24000)
            self.assertEqual(checked["channels"], 1)
            self.assertLessEqual(checked["bit_rate"], 42000)

            # Second call is a no-op (no double lossy re-encode).
            before_bytes = out_mp3.read_bytes()
            changed = ensure_delivery_mp3(out_mp3)
            self.assertFalse(changed)
            self.assertEqual(out_mp3.read_bytes(), before_bytes)

    def test_ensure_delivery_mp3_compresses_high_bitrate_mp3(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_wav = root / "src.wav"
            high_mp3 = root / "high.mp3"
            _write_sine_wav(src_wav, sample_rate=44100, channels=2, duration=1.0)
            transcode_to_delivery_mp3(
                src_wav,
                high_mp3,
                bitrate="128k",
                sample_rate=44100,
                channels=2,
            )
            ok_before, _ = is_delivery_mp3_compliant(high_mp3)
            self.assertFalse(ok_before)
            size_before = high_mp3.stat().st_size

            changed = ensure_delivery_mp3(high_mp3)
            self.assertTrue(changed)
            ok_after, after_info = is_delivery_mp3_compliant(high_mp3)
            self.assertTrue(ok_after, after_info)
            self.assertLess(high_mp3.stat().st_size, size_before)

    def test_narration_intermediates_stay_24k_mono_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_wav = root / "src.wav"
            padded_wav = root / "padded.wav"
            silence_wav = root / "silence.wav"
            _write_sine_wav(src_wav, sample_rate=24000, channels=1, duration=0.5)

            narrator = Task4DExplanationNarrator()
            narrator._pad_to_duration(src_wav, padded_wav, 1.0)
            narrator._generate_silence(silence_wav, 0.5)

            p_info = probe_audio_info(padded_wav)
            self.assertEqual(p_info["sample_rate"], 24000)
            self.assertEqual(p_info["channels"], 1)
            self.assertIn("pcm", p_info["codec_name"])
            self.assertAlmostEqual(p_info["duration"], 1.0, delta=0.05)

            s_info = probe_audio_info(silence_wav)
            self.assertEqual(s_info["sample_rate"], 24000)
            self.assertEqual(s_info["channels"], 1)
            self.assertIn("pcm", s_info["codec_name"])


if __name__ == "__main__":
    unittest.main()
