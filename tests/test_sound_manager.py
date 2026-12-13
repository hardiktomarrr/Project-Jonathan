"""Tests for low-latency PCM preloading, silence trimming, mixing, and audio sink lifecycle."""

from __future__ import annotations

import array
import os
from pathlib import Path
import struct
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtMultimedia import QAudio
from PySide6.QtWidgets import QApplication
import pytest

from jonathan.audio.sound_manager import (
    SoundCategory,
    SoundManager,
    _ActiveVoice,
    _decode_wav_fast,
    mix_pcm_frames,
    trim_pcm_silence,
)
from jonathan.settings import Settings, get_assets_dir


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_pcm_wav(path: Path, samples: list[int], channels: int = 1, rate: int = 48000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def test_real_assets_predecoded_and_leading_silence_trimmed(qapp) -> None:
    sm = SoundManager(get_assets_dir(), Settings())
    assert sm.asset_counts() == {"copy": 1, "paste": 1}
    assert sm.cached_pcm_counts() == {"copy": 1, "paste": 1}

    copy_path = sm._pools[SoundCategory.COPY][0]
    paste_path = sm._pools[SoundCategory.PASTE][0]
    copy_pcm = sm._pcm_cache[copy_path]
    paste_pcm = sm._pcm_cache[paste_path]

    assert len(copy_pcm) > 10000
    assert len(paste_pcm) > 10000
    # Copy starts immediately; paste has dead leading silence trimmed in memory.
    assert max(abs(x) for x in copy_pcm[:480]) >= 500
    assert max(abs(x) for x in paste_pcm[:960]) >= 96
    sm.stop()


def test_trim_pcm_silence_trims_edges_and_protects_short_or_quiet_clips() -> None:
    rate = 48000
    # 100ms silence + 100ms loud signal + 100ms silence (stereo)
    lead = [0, 0] * 4800
    body = [5000, -5000] * 4800
    tail = [0, 0] * 4800
    samples = array.array("h", lead + body + tail)

    trimmed = trim_pcm_silence(samples, rate, channels=2)
    # Leading 100ms trimmed, trailing kept to ~10ms pad -> ~110ms total
    assert len(trimmed) < len(samples)
    assert len(trimmed) >= 4800 * 2
    # Fade-in applied at sample 0 so no hard DC jump
    assert trimmed[0] == 0

    # Ultra-short quiet clip must not be emptied
    tiny = array.array("h", [10, 10] * 100)
    assert trim_pcm_silence(tiny, rate, channels=2) == tiny


def test_decode_wav_fast_handles_mono_and_stereo_pcm(tmp_path: Path) -> None:
    mono_wav = tmp_path / "mono.wav"
    _write_pcm_wav(mono_wav, [100, -200, 300], channels=1, rate=48000)
    decoded_mono = _decode_wav_fast(mono_wav, target_rate=48000, target_channels=2)
    assert decoded_mono == array.array("h", [100, 100, -200, -200, 300, 300])

    stereo_wav = tmp_path / "stereo.wav"
    _write_pcm_wav(stereo_wav, [10, 20, 30, 40], channels=2, rate=48000)
    decoded_stereo = _decode_wav_fast(stereo_wav, target_rate=48000, target_channels=2)
    assert decoded_stereo == array.array("h", [10, 20, 30, 40])


def test_mix_pcm_frames_single_attenuated_and_polyphonic_clamped() -> None:
    # Single voice attenuated by 0.5
    v1 = _ActiveVoice(samples=array.array("h", [1000, -2000, 3000]), offset=0, gain=0.5)
    raw = mix_pcm_frames([v1], 4)
    out = array.array("h")
    out.frombytes(raw)
    assert list(out) == [500, -1000, 1500, 0]
    assert v1.offset == 3

    # Polyphonic overlap with clipping protection
    va = _ActiveVoice(samples=array.array("h", [25000, -25000]), offset=0, gain=1.0)
    vb = _ActiveVoice(samples=array.array("h", [25000, -25000]), offset=0, gain=1.0)
    raw2 = mix_pcm_frames([va, vb], 2)
    out2 = array.array("h")
    out2.frombytes(raw2)
    assert list(out2) == [32767, -32768]


def test_sound_manager_pushes_immediately_and_auto_stops_after_warm_idle(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    copy_wav = tmp_path / "assets" / "sounds" / "copy" / "c.wav"
    _write_pcm_wav(copy_wav, [4000, -4000] * 480, channels=2, rate=48000)

    now = [100.0]
    monkeypatch.setattr("jonathan.audio.sound_manager.time.monotonic", lambda: now[0])

    sm = SoundManager(tmp_path / "assets", Settings(master_volume=1.0, copy_volume=1.0))

    written_buf = QBuffer()
    written_buf.open(QIODevice.OpenModeFlag.WriteOnly)

    class FakeSink:
        def __init__(self) -> None:
            self._state = QAudio.State.StoppedState
            self._buf_size = 3840

        def setBufferSize(self, sz: int) -> None:
            self._buf_size = sz

        def bufferSize(self) -> int:
            return self._buf_size

        def start(self):
            self._state = QAudio.State.ActiveState
            return written_buf

        def stop(self) -> None:
            self._state = QAudio.State.StoppedState

        def state(self):
            return self._state

        def error(self):
            return QAudio.Error.NoError

        def bytesFree(self) -> int:
            return 1920

    fake_sink = FakeSink()
    monkeypatch.setattr(sm._device, "isNull", lambda: False)
    sm._sink = fake_sink  # type: ignore[assignment]

    # Trigger copy -> immediately pushes PCM into sink without waiting for timer
    assert sm.play(SoundCategory.COPY) is True
    assert fake_sink.state() == QAudio.State.ActiveState
    assert written_buf.size() == 1920
    assert any(b != 0 for b in bytes(written_buf.data()))

    # Drain remaining voice samples
    sm._pump_audio()
    assert sm._active_voices == []

    # Within warm idle window: sink stays active
    now[0] += 5.0
    sm._pump_audio()
    assert fake_sink.state() == QAudio.State.ActiveState

    # After WARM_IDLE_SECONDS: sink stops cleanly
    now[0] += sm.WARM_IDLE_SECONDS + 1.0
    sm._pump_audio()
    assert fake_sink.state() == QAudio.State.StoppedState

    # Muted or paused blocks normal play, but force=True still plays
    sm.settings = Settings(mute_all=True)
    assert sm.play(SoundCategory.COPY) is False
    assert sm.play(SoundCategory.COPY, force=True) is True
    sm.stop()
