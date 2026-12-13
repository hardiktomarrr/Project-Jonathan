"""Low-latency pre-decoded audio asset loading and playback via PySide6 QtMultimedia."""

from __future__ import annotations

import array
from dataclasses import dataclass
from enum import Enum
import logging
import math
from pathlib import Path
import random
import struct
import sys
import tempfile
import time
import wave

from PySide6.QtCore import QCoreApplication, QEventLoop, QIODevice, QObject, Qt, QTimer, QUrl
from PySide6.QtMultimedia import (
    QAudio,
    QAudioDecoder,
    QAudioDevice,
    QAudioFormat,
    QAudioOutput,
    QAudioSink,
    QMediaDevices,
    QMediaPlayer,
)

from jonathan.settings import Settings

logger = logging.getLogger(__name__)

SUPPORTED_AUDIO_EXTENSIONS = {".wav", ".ogg", ".mp3", ".flac", ".m4a"}

DEFAULT_SAMPLE_RATE = 48000
TARGET_CHANNELS = 2
SAMPLE_WIDTH_BYTES = 2
LEADING_SILENCE_THRESHOLD = 96  # ~ -50.6 dB in 16-bit signed PCM
TRAILING_SILENCE_THRESHOLD = 32  # ~ -60.2 dB in 16-bit signed PCM


class SoundCategory(str, Enum):
    COPY = "copy"
    PASTE = "paste"


@dataclass
class _ActiveVoice:
    samples: array.array
    offset: int = 0
    gain: float = 1.0


def _synthesize_fallback_wav(category: SoundCategory, target_path: Path) -> Path:
    """Create a brief procedural WAV fallback when user audio assets are absent."""
    sample_rate = 22050
    rng = random.Random(42)
    duration_s = 0.24 if category == SoundCategory.COPY else 0.34

    n_samples = int(sample_rate * duration_s)
    frames = bytearray()

    for i in range(n_samples):
        t = i / sample_rate
        progress = i / max(1, n_samples - 1)
        envelope = (
            math.sin(math.pi * min(1.0, progress / 0.12))
            if progress < 0.12
            else (1.0 - progress) ** 1.6
        )

        if category == SoundCategory.COPY:
            # Deep metallic low growl
            val = (
                0.55 * math.sin(2.0 * math.pi * (68.0 - 12.0 * progress) * t)
                + 0.28 * math.sin(2.0 * math.pi * 136.0 * t)
                + 0.17 * (rng.random() * 2.0 - 1.0) * (1.0 - progress)
            )
        else:
            # Rushing air whoosh + sub-thump
            freq = 160.0 - 95.0 * progress
            val = (
                0.45 * math.sin(2.0 * math.pi * freq * t)
                + 0.55 * (rng.random() * 2.0 - 1.0) * math.sin(math.pi * progress)
            )

        sample = max(-1.0, min(1.0, val * envelope * 0.65))
        frames.extend(struct.pack("<h", int(sample * 32767)))

    target_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return target_path


def is_standard_pcm_wav(path: Path) -> bool:
    """Return True if path is a 1- or 2-channel standard PCM WAV."""
    if path.suffix.lower() != ".wav":
        return False
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.getnchannels() in (1, 2) and wf.getcomptype() == "NONE"
    except Exception:
        return False


def trim_pcm_silence(
    samples: array.array,
    sample_rate: int,
    channels: int,
    leading_threshold: int = LEADING_SILENCE_THRESHOLD,
    trailing_threshold: int = TRAILING_SILENCE_THRESHOLD,
) -> array.array:
    """Trim dead digital silence at the edges of a PCM buffer without altering disk files."""
    if channels <= 0 or len(samples) < channels:
        return samples

    total_frames = len(samples) // channels
    first_frame = 0
    while first_frame < total_frames:
        base = first_frame * channels
        frame_peak = max(abs(samples[base + ch]) for ch in range(channels))
        if frame_peak >= leading_threshold:
            break
        first_frame += 1

    if first_frame >= total_frames:
        return samples

    last_frame = total_frames - 1
    while last_frame > first_frame:
        base = last_frame * channels
        frame_peak = max(abs(samples[base + ch]) for ch in range(channels))
        if frame_peak >= trailing_threshold:
            break
        last_frame -= 1

    tail_pad = min(total_frames - 1, last_frame + max(0, int(sample_rate * 0.01)))
    trimmed_frames = tail_pad - first_frame + 1
    min_keep_frames = max(1, int(sample_rate * 0.04))
    if trimmed_frames < min_keep_frames:
        return samples

    if first_frame == 0 and tail_pad == total_frames - 1:
        return samples

    sliced = array.array("h", samples[first_frame * channels : (tail_pad + 1) * channels])
    if first_frame > 0:
        # Apply a 3ms micro-ramp at the cut point to avoid clicks.
        fade_frames = min(trimmed_frames, max(1, int(sample_rate * 0.003)))
        for f in range(fade_frames):
            scale = f / fade_frames
            base = f * channels
            for ch in range(channels):
                sliced[base + ch] = int(sliced[base + ch] * scale)
    return sliced


def _decode_wav_fast(path: Path, target_rate: int, target_channels: int) -> array.array | None:
    """Fast pure-Python reader for matching-rate 16-bit PCM WAV files."""
    if not is_standard_pcm_wav(path):
        return None
    try:
        with wave.open(str(path), "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            if sampwidth != 2 or framerate != target_rate or n_channels not in (1, 2):
                return None
            raw = wf.readframes(wf.getnframes())
    except Exception:
        return None

    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()

    if n_channels == target_channels:
        return samples
    if n_channels == 1 and target_channels == 2:
        stereo = array.array("h", [0] * (len(samples) * 2))
        stereo[0::2] = samples
        stereo[1::2] = samples
        return stereo
    return None


def _decode_with_qdecoder(
    path: Path,
    audio_format: QAudioFormat,
    timeout_ms: int = 3000,
) -> array.array | None:
    """Decode any QtMultimedia-supported audio file into host-endian Int16 PCM."""
    if QCoreApplication.instance() is None or not path.is_file():
        return None

    decoder = QAudioDecoder()
    decoder.setAudioFormat(audio_format)
    decoder.setSource(QUrl.fromLocalFile(str(path)))

    chunks: list[bytes] = []
    loop = QEventLoop()
    had_error = False

    def drain() -> None:
        while decoder.bufferAvailable():
            buf = decoder.read()
            if buf.isValid():
                chunks.append(bytes(buf.data()))

    def on_finished() -> None:
        drain()
        loop.quit()

    def on_error(_err: object) -> None:
        nonlocal had_error
        had_error = True
        logger.debug("QAudioDecoder failed for %s: %s", path, decoder.errorString())
        loop.quit()

    decoder.bufferReady.connect(drain)
    decoder.finished.connect(on_finished)
    decoder.error.connect(on_error)

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)

    try:
        decoder.start()
        loop.exec()
        drain()
    finally:
        timer.stop()
        try:
            decoder.stop()
        except Exception:
            pass
        decoder.deleteLater()

    if had_error and not chunks:
        return None

    raw = b"".join(chunks)
    frame_bytes = max(2, audio_format.bytesPerFrame())
    usable = len(raw) - (len(raw) % frame_bytes)
    if usable <= 0:
        return None

    samples = array.array("h")
    samples.frombytes(memoryview(raw)[:usable])
    return samples


def mix_pcm_frames(voices: list[_ActiveVoice], n_samples: int) -> bytes:
    """Mix active PCM voices into a clamped Int16 stereo byte buffer."""
    if n_samples <= 0:
        return b""
    if not voices:
        return b"\x00" * (n_samples * SAMPLE_WIDTH_BYTES)

    if len(voices) == 1:
        voice = voices[0]
        avail = min(n_samples, len(voice.samples) - voice.offset)
        if avail <= 0:
            voice.offset = len(voice.samples)
            return b"\x00" * (n_samples * SAMPLE_WIDTH_BYTES)
        chunk = voice.samples[voice.offset : voice.offset + avail]
        voice.offset += avail
        if voice.gain >= 0.999:
            out = chunk
        else:
            gain = voice.gain
            out = array.array("h", (int(s * gain) for s in chunk))
        if avail < n_samples:
            out.extend([0] * (n_samples - avail))
        return out.tobytes()

    acc = [0] * n_samples
    for voice in voices:
        avail = min(n_samples, len(voice.samples) - voice.offset)
        if avail <= 0:
            voice.offset = len(voice.samples)
            continue
        chunk = voice.samples[voice.offset : voice.offset + avail]
        voice.offset += avail
        gain = voice.gain
        if gain >= 0.999:
            for i in range(avail):
                acc[i] += chunk[i]
        else:
            for i in range(avail):
                acc[i] += int(chunk[i] * gain)

    clamped = array.array("h", (32767 if v > 32767 else (-32768 if v < -32768 else v) for v in acc))
    return clamped.tobytes()


class SoundManager(QObject):
    """Discovers, pre-decodes into RAM, and plays copy and paste audio cues."""

    WARM_IDLE_SECONDS = 20.0
    BUFFER_MS = 60
    WARM_FILL_MS = 22
    PUMP_INTERVAL_MS = 8
    MAX_ACTIVE_VOICES = 8

    def __init__(
        self,
        assets_dir: Path,
        settings: Settings,
        rng: random.Random | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.assets_dir = assets_dir
        self._settings = settings
        self._rng = rng or random.Random()
        self._pools: dict[SoundCategory, list[Path]] = {c: [] for c in SoundCategory}
        self._pcm_cache: dict[Path, array.array] = {}
        self._fallbacks: dict[SoundCategory, Path] = {}
        self._fallback_dir: Path | None = None

        self._media_devices = QMediaDevices(self)
        self._media_devices.audioOutputsChanged.connect(self._on_audio_outputs_changed)

        self._device: QAudioDevice = QAudioDevice()
        self._device_id: bytes = b""
        self._format: QAudioFormat = self._build_format(DEFAULT_SAMPLE_RATE, TARGET_CHANNELS)
        self._frame_bytes: int = TARGET_CHANNELS * SAMPLE_WIDTH_BYTES
        self._buffer_bytes: int = 0
        self._warm_fill_bytes: int = 0
        self._silence_buf: bytes = b""
        self._refresh_audio_device()

        self._sink: QAudioSink | None = None
        self._sink_io: QIODevice | None = None
        self._active_voices: list[_ActiveVoice] = []
        self._last_audio_ts: float = 0.0

        self._pump_timer = QTimer(self)
        self._pump_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._pump_timer.setInterval(self.PUMP_INTERVAL_MS)
        self._pump_timer.timeout.connect(self._pump_audio)

        # Rare last-resort fallback if a file cannot be pre-decoded by QAudioDecoder.
        self._media_players: list[tuple[QMediaPlayer, QAudioOutput]] = []
        self._max_active_players = 4

        self.reload_assets()

    @property
    def settings(self) -> Settings:
        return self._settings

    @settings.setter
    def settings(self, value: Settings) -> None:
        self._settings = value
        if value.paused or value.mute_all:
            self.stop()

    @staticmethod
    def _build_format(sample_rate: int, channels: int) -> QAudioFormat:
        fmt = QAudioFormat()
        fmt.setSampleRate(sample_rate)
        fmt.setChannelCount(channels)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        return fmt

    def _refresh_audio_device(self) -> bool:
        """Select the default audio device and compatible Int16 PCM format."""
        prev_rate = self._format.sampleRate()
        prev_channels = self._format.channelCount()

        dev = QMediaDevices.defaultAudioOutput()
        self._device = dev
        self._device_id = bytes(dev.id()) if not dev.isNull() else b""

        chosen = self._build_format(DEFAULT_SAMPLE_RATE, TARGET_CHANNELS)
        if not dev.isNull():
            candidates = [
                self._build_format(DEFAULT_SAMPLE_RATE, TARGET_CHANNELS),
                self._build_format(44100, TARGET_CHANNELS),
            ]
            pref = dev.preferredFormat()
            if pref.sampleRate() > 0:
                candidates.append(self._build_format(pref.sampleRate(), TARGET_CHANNELS))
                if pref.channelCount() in (1, 2):
                    candidates.append(self._build_format(pref.sampleRate(), pref.channelCount()))
            for cand in candidates:
                if dev.isFormatSupported(cand):
                    chosen = cand
                    break

        self._format = chosen
        self._frame_bytes = max(2, chosen.bytesPerFrame())
        rate = max(8000, chosen.sampleRate())
        self._buffer_bytes = int(rate * (self.BUFFER_MS / 1000.0)) * self._frame_bytes
        self._warm_fill_bytes = int(rate * (self.WARM_FILL_MS / 1000.0)) * self._frame_bytes
        self._silence_buf = b"\x00" * max(self._buffer_bytes, 4096)

        return (chosen.sampleRate() != prev_rate) or (chosen.channelCount() != prev_channels)

    def _on_audio_outputs_changed(self) -> None:
        new_dev = QMediaDevices.defaultAudioOutput()
        new_id = bytes(new_dev.id()) if not new_dev.isNull() else b""
        if new_id == self._device_id:
            return
        self.stop()
        self._sink = None
        format_changed = self._refresh_audio_device()
        if format_changed:
            self._pcm_cache.clear()
            for category in SoundCategory:
                for p in self._pools.get(category, []):
                    self._preload_file(p)
        logger.info("Default audio output changed; audio sink reset.")

    def reload_assets(self) -> dict[SoundCategory, list[Path]]:
        """Scan assets/sounds/{copy,paste} and pre-decode all audio files into RAM."""
        self.stop()
        self._pcm_cache.clear()
        sounds_root = self.assets_dir / "sounds"
        for category in SoundCategory:
            folder = sounds_root / category.value
            if folder.is_dir():
                files = sorted(
                    p
                    for p in folder.iterdir()
                    if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS
                )
            else:
                files = []
            self._pools[category] = files
            for p in files:
                self._preload_file(p)
            logger.info("Loaded %d %s sound asset(s).", len(files), category.value)
        return dict(self._pools)

    def _preload_file(self, path: Path) -> array.array | None:
        cached = self._pcm_cache.get(path)
        if cached is not None:
            return cached

        rate = self._format.sampleRate()
        channels = self._format.channelCount()
        samples = _decode_wav_fast(path, rate, channels)
        if samples is None:
            samples = _decode_with_qdecoder(path, self._format)
        if samples is None or len(samples) == 0:
            return None

        trimmed = trim_pcm_silence(samples, rate, channels)
        self._pcm_cache[path] = trimmed
        return trimmed

    def asset_counts(self) -> dict[str, int]:
        """Return counts of user-provided sounds per category."""
        return {c.value: len(paths) for c, paths in self._pools.items()}

    def cached_pcm_counts(self) -> dict[str, int]:
        """Return counts of pre-decoded in-memory PCM clips per category."""
        return {
            c.value: sum(1 for p in paths if p in self._pcm_cache)
            for c, paths in self._pools.items()
        }

    def effective_volume(self, category: SoundCategory) -> float:
        """Compute [0.0, 1.0] playback volume respecting mute and category levels."""
        if self._settings.mute_all or self._settings.paused:
            return 0.0
        if category == SoundCategory.COPY:
            if not self._settings.enable_copy_sound:
                return 0.0
            cat_vol = self._settings.copy_volume
        else:
            if not self._settings.enable_paste_sound:
                return 0.0
            cat_vol = self._settings.paste_volume

        return max(0.0, min(1.0, self._settings.master_volume * cat_vol))

    def play(self, category: SoundCategory, force: bool = False) -> bool:
        """Play a randomized pre-decoded sound from the given category without delay."""
        if force:
            volume = max(0.05, self._settings.master_volume)
        else:
            volume = self.effective_volume(category)
        if volume <= 0.0:
            return False

        sound_path = self._pick_sound_path(category)
        if sound_path is None:
            return False

        try:
            pcm = self._preload_file(sound_path)
            if pcm is not None and len(pcm) > 0:
                if self._device.isNull():
                    # Headless / no audio hardware available: decoded asset is ready, no error.
                    return True
                self._enqueue_voice(pcm, volume)
                return True
            self._play_media_fallback(sound_path, volume)
            return True
        except Exception as exc:
            logger.warning("Audio playback failed for %s: %s", sound_path, exc)
            return False

    def stop(self) -> None:
        """Stop active playback, timers, and release the audio sink cleanly."""
        self._pump_timer.stop()
        self._active_voices.clear()
        self._sink_io = None
        if self._sink is not None:
            try:
                if self._sink.state() != QAudio.State.StoppedState:
                    self._sink.stop()
            except Exception:
                pass
        for player, _output in self._media_players:
            try:
                player.stop()
            except Exception:
                pass

    def _enqueue_voice(self, pcm: array.array, volume: float) -> None:
        if len(self._active_voices) >= self.MAX_ACTIVE_VOICES:
            self._active_voices.pop(0)
        self._active_voices.append(_ActiveVoice(samples=pcm, offset=0, gain=volume))
        self._last_audio_ts = time.monotonic()

        if self._ensure_sink_started():
            self._pump_audio()
            if not self._pump_timer.isActive():
                self._pump_timer.start()

    def _ensure_sink_started(self) -> bool:
        if self._device.isNull():
            return False
        if self._sink is None:
            self._sink = QAudioSink(self._device, self._format, self)
            if self._buffer_bytes > 0:
                self._sink.setBufferSize(self._buffer_bytes)
        if self._sink.state() == QAudio.State.StoppedState or self._sink_io is None:
            self._sink_io = self._sink.start()
            if self._sink_io is None or self._sink.error() == QAudio.Error.OpenError:
                logger.debug("QAudioSink failed to open audio device (%s).", self._sink.error())
                self._sink_io = None
                return False
        return True

    def _pump_audio(self) -> None:
        if self._sink is None or self._sink_io is None:
            self._pump_timer.stop()
            return
        if self._sink.state() == QAudio.State.StoppedState:
            self._sink_io = None
            self._pump_timer.stop()
            return

        bytes_free = self._sink.bytesFree()
        aligned_free = bytes_free - (bytes_free % self._frame_bytes)

        if self._active_voices:
            self._last_audio_ts = time.monotonic()
            if aligned_free <= 0:
                return
            n_frames = aligned_free // self._frame_bytes
            n_samples = n_frames * self._format.channelCount()
            data = mix_pcm_frames(self._active_voices, n_samples)
            self._sink_io.write(data)
            self._active_voices = [v for v in self._active_voices if v.offset < len(v.samples)]
            return

        # Keep the sink warm briefly after playback so PipeWire/WASAPI does not suspend mid-workflow.
        if (time.monotonic() - self._last_audio_ts) >= self.WARM_IDLE_SECONDS:
            self.stop()
            return

        buf_size = self._sink.bufferSize()
        in_buf = max(0, buf_size - bytes_free)
        needed = self._warm_fill_bytes - in_buf
        if needed <= 0:
            return
        aligned_needed = min(aligned_free, needed - (needed % self._frame_bytes))
        if aligned_needed > 0:
            if aligned_needed <= len(self._silence_buf):
                self._sink_io.write(self._silence_buf[:aligned_needed])
            else:
                self._sink_io.write(b"\x00" * aligned_needed)

    def _pick_sound_path(self, category: SoundCategory) -> Path | None:
        pool = self._pools.get(category, [])
        if pool:
            return self._rng.choice(pool)
        return self._get_or_create_fallback(category)

    def _get_or_create_fallback(self, category: SoundCategory) -> Path | None:
        cached = self._fallbacks.get(category)
        if cached is not None and cached.exists():
            return cached
        try:
            if self._fallback_dir is None:
                self._fallback_dir = Path(tempfile.mkdtemp(prefix="jonathan-sounds-"))
            path = self._fallback_dir / f"fallback_{category.value}.wav"
            _synthesize_fallback_wav(category, path)
            self._fallbacks[category] = path
            self._preload_file(path)
            return path
        except Exception as exc:
            logger.debug("Could not generate fallback sound: %s", exc)
            return None

    def _play_media_fallback(self, path: Path, volume: float) -> None:
        pair: tuple[QMediaPlayer, QAudioOutput] | None = None
        for candidate_player, candidate_output in self._media_players:
            if candidate_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                pair = (candidate_player, candidate_output)
                break
        if pair is None:
            if len(self._media_players) < self._max_active_players:
                player = QMediaPlayer(self)
                output = QAudioOutput(self)
                player.setAudioOutput(output)
                pair = (player, output)
                self._media_players.append(pair)
            else:
                pair = self._media_players[0]
                pair[0].stop()

        player, output = pair
        output.setVolume(volume)
        player.setSource(QUrl.fromLocalFile(str(path)))
        player.play()
