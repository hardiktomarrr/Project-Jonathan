"""Sound asset loading and playback via PySide6 QtMultimedia."""

from __future__ import annotations

import logging
import math
import random
import struct
import tempfile
import wave
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QSoundEffect

from jonathan.settings import Settings

logger = logging.getLogger(__name__)

SUPPORTED_AUDIO_EXTENSIONS = {".wav", ".ogg", ".mp3", ".flac", ".m4a"}


class SoundCategory(str, Enum):
    COPY = "copy"
    PASTE = "paste"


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
        envelope = math.sin(math.pi * min(1.0, progress / 0.12)) if progress < 0.12 else (1.0 - progress) ** 1.6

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
    """Return True if path is a 1- or 2-channel standard PCM WAV suitable for QSoundEffect."""
    if path.suffix.lower() != ".wav":
        return False
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.getnchannels() in (1, 2) and wf.getcomptype() == "NONE"
    except Exception:
        return False


class SoundManager(QObject):
    """Discovers and plays copy and paste audio cues."""

    def __init__(
        self,
        assets_dir: Path,
        settings: Settings,
        rng: random.Random | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.assets_dir = assets_dir
        self.settings = settings
        self._rng = rng or random.Random()
        self._pools: dict[SoundCategory, list[Path]] = {c: [] for c in SoundCategory}
        self._wav_compat_cache: dict[Path, bool] = {}
        self._fallbacks: dict[SoundCategory, Path] = {}
        self._fallback_dir: Path | None = None
        self._wav_players: list[QSoundEffect] = []
        self._media_players: list[tuple[QMediaPlayer, QAudioOutput]] = []
        self._max_active_players = 6
        self.reload_assets()

    def reload_assets(self) -> dict[SoundCategory, list[Path]]:
        """Scan assets/sounds/{copy,paste} for audio files."""
        self._wav_compat_cache.clear()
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
            for p in files:
                if p.suffix.lower() == ".wav":
                    self._wav_compat_cache[p] = is_standard_pcm_wav(p)
            self._pools[category] = files
            logger.info("Loaded %d %s sound asset(s).", len(files), category.value)
        return dict(self._pools)

    def asset_counts(self) -> dict[str, int]:
        """Return counts of user-provided sounds per category."""
        return {c.value: len(paths) for c, paths in self._pools.items()}

    def effective_volume(self, category: SoundCategory) -> float:
        """Compute [0.0, 1.0] playback volume respecting mute and category levels."""
        if self.settings.mute_all or self.settings.paused:
            return 0.0
        if category == SoundCategory.COPY:
            if not self.settings.enable_copy_sound:
                return 0.0
            cat_vol = self.settings.copy_volume
        else:
            if not self.settings.enable_paste_sound:
                return 0.0
            cat_vol = self.settings.paste_volume

        return max(0.0, min(1.0, self.settings.master_volume * cat_vol))

    def play(self, category: SoundCategory, force: bool = False) -> bool:
        """Play a randomized sound from the given category without blocking."""
        if force:
            volume = max(0.05, self.settings.master_volume)
        else:
            volume = self.effective_volume(category)
        if volume <= 0.0:
            return False

        sound_path = self._pick_sound_path(category)
        if sound_path is None:
            return False

        try:
            use_qsound = self._wav_compat_cache.get(
                sound_path,
                is_standard_pcm_wav(sound_path) if sound_path.suffix.lower() == ".wav" else False,
            )
            if use_qsound:
                self._play_wav(sound_path, volume)
            else:
                self._play_media(sound_path, volume)
            return True
        except Exception as exc:
            logger.warning("Audio playback failed for %s: %s", sound_path, exc)
            return False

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
            return path
        except Exception as exc:
            logger.debug("Could not generate fallback sound: %s", exc)
            return None

    def _play_wav(self, path: Path, volume: float) -> None:
        # Reuse an idle QSoundEffect if available, else append up to cap.
        effect: QSoundEffect | None = None
        for candidate in self._wav_players:
            if not candidate.isPlaying():
                effect = candidate
                break
        if effect is None:
            if len(self._wav_players) < self._max_active_players:
                effect = QSoundEffect(self)
                self._wav_players.append(effect)
            else:
                effect = self._wav_players[0]
                effect.stop()

        effect.setSource(QUrl.fromLocalFile(str(path)))
        effect.setVolume(volume)
        effect.play()

    def _play_media(self, path: Path, volume: float) -> None:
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
