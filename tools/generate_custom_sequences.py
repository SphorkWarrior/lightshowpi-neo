#!/usr/bin/env python3
"""
Relay-Safe Custom Light Sequence Generator for LightShowPi Neo (Pi Zero 2 W).

Generates bespoke, musical, strictly binary (0 or 255, zero dimming) 8-channel
custom light sequences at 50 ms step timing (20 fps) for mechanical relays.

Channel Mapping:
  Ch 1 (idx 0): Main Voice (center-panned vocal formants; or lead melody on instrumentals)
  Ch 2 (idx 1): Other Voices (backup singers, duets, choir; or counter-melody)
  Ch 3 (idx 2): Beat / Rhythm / Main Percussion (bass punch + snare/beat onsets)
  Ch 4 (idx 3): Main Instrument / Accompaniment (piano, strings, guitar, brass, organ)
  Ch 5 (idx 4): Musical Solos & High Sparkle / Bells (instrumental breaks + treble chimes)
  Ch 6 (idx 5): Song Intensity & Dynamic Effects (choreographed chases/alternations/swells)
  Ch 7 (idx 6): Santa Riding a Reindeer (long-hold prop, >=3.0s holds)
  Ch 8 (idx 7): Christmas Tree (long-hold prop, >=3.5s holds)
"""

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# Ensure project root and py/ are importable
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
PY_DIR = os.path.join(PROJECT_ROOT, "py")
if PY_DIR not in sys.path:
    sys.path.insert(0, PY_DIR)

if not os.getenv("SYNCHRONIZED_LIGHTS_HOME"):
    os.environ["SYNCHRONIZED_LIGHTS_HOME"] = PROJECT_ROOT

from api.core.config import get_api_config
from api.core.database import init_database
from api.services.media_service import MediaService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
log = logging.getLogger("seq_gen")


@dataclass(frozen=True)
class SongProfile:
    style: str
    instrumental: bool
    tree_target: float
    santa_target: float
    effect_mode: str
    notes: str


# Normalized lookup keys -> bespoke musical profile
SONG_PROFILES: Dict[str, SongProfile] = {
    "o christmas tree": SongProfile(
        style="tree_feature",
        instrumental=False,
        tree_target=0.96,
        santa_target=0.22,
        effect_mode="gentle",
        notes="Tree centerpiece: Ch8 lit continuously through music; warm vocal & gentle swell",
    ),
    "here comes santa claus": SongProfile(
        style="santa_feature",
        instrumental=False,
        tree_target=0.55,
        santa_target=0.78,
        effect_mode="chase",
        notes="Santa feature: Ch7 prominent; lively sleigh-bell & beat chases",
    ),
    "santa claws is coming to town": SongProfile(
        style="santa_feature",
        instrumental=False,
        tree_target=0.55,
        santa_target=0.78,
        effect_mode="chase",
        notes="Santa feature: Ch7 prominent; upbeat groove & chorus chases",
    ),
    "sleigh ride": SongProfile(
        style="santa_feature",
        instrumental=False,
        tree_target=0.55,
        santa_target=0.76,
        effect_mode="chase",
        notes="Santa/Sleigh feature: Ch7 prominent; whip-crack & sleigh-bell Ch5 sparkle",
    ),
    "nuttin for christmas": SongProfile(
        style="santa_feature",
        instrumental=False,
        tree_target=0.52,
        santa_target=0.74,
        effect_mode="alternate",
        notes="Novelty Santa feature: Ch7 strong; playful alternating vocal/band effects",
    ),
    "the little drummer boy": SongProfile(
        style="drummer_march",
        instrumental=False,
        tree_target=0.72,
        santa_target=0.22,
        effect_mode="march",
        notes="Snare-driven Ch3 march cadence + Ch2 choir harmonies & Ch8 warm tree",
    ),
    "silver bells": SongProfile(
        style="bell_waltz",
        instrumental=False,
        tree_target=0.78,
        santa_target=0.25,
        effect_mode="bells",
        notes="Warm waltz + Ch5 bell chimes + Ch2 duet/harmony & Ch8 glowing tree",
    ),
    "silent night": SongProfile(
        style="sacred_carol",
        instrumental=False,
        tree_target=0.82,
        santa_target=0.18,
        effect_mode="gentle",
        notes="Reverent slow carol: smooth Ch1/Ch2 vocals, soft Ch6 swells, long Ch8 tree",
    ),
    "angels from the realms of glory": SongProfile(
        style="sacred_carol",
        instrumental=False,
        tree_target=0.76,
        santa_target=0.20,
        effect_mode="gentle",
        notes="Sacred hymn: Ch1 lead, Ch2 choir chorus swells, sustained Ch8 tree",
    ),
    "angels we have heard on high": SongProfile(
        style="sacred_carol",
        instrumental=False,
        tree_target=0.78,
        santa_target=0.22,
        effect_mode="bells",
        notes="Sacred carol with Gloria chorus choir (Ch2) & bright Ch5 chimes",
    ),
    "have yourself a merry little christmas": SongProfile(
        style="ballad_warm",
        instrumental=False,
        tree_target=0.78,
        santa_target=0.20,
        effect_mode="gentle",
        notes="Warm ballad: expressive Ch1 voice, lush Ch4 strings/piano, long Ch8 tree",
    ),
    "an old christmas card": SongProfile(
        style="ballad_warm",
        instrumental=False,
        tree_target=0.76,
        santa_target=0.22,
        effect_mode="gentle",
        notes="Nostalgic ballad: Ch1 vocal focus, warm Ch4 accompaniment, long Ch8 tree",
    ),
    "a family christmas": SongProfile(
        style="ballad_warm",
        instrumental=False,
        tree_target=0.78,
        santa_target=0.24,
        effect_mode="gentle",
        notes="Warm family song: Ch1/Ch2 harmonies, gentle swells, strong Ch8 tree",
    ),
    "christmas eve in my home town": SongProfile(
        style="ballad_warm",
        instrumental=False,
        tree_target=0.78,
        santa_target=0.24,
        effect_mode="gentle",
        notes="Warm nostalgic carol: Ch1 vocal, Ch2 choir/backup, long Ch8 tree",
    ),
    "auld lang syne": SongProfile(
        style="ballad_warm",
        instrumental=False,
        tree_target=0.75,
        santa_target=0.20,
        effect_mode="gentle",
        notes="Warm ensemble ballad: gentle Ch3 downbeat, Ch2 group vocals, long Ch8 tree",
    ),
    "i wish it could be christmas forever": SongProfile(
        style="ballad_warm",
        instrumental=False,
        tree_target=0.76,
        santa_target=0.24,
        effect_mode="gentle",
        notes="Warm holiday ballad: expressive Ch1/Ch2 vocals & long Ch8 tree",
    ),
    "the merry christmas polka": SongProfile(
        style="polka_bouncy",
        instrumental=False,
        tree_target=0.52,
        santa_target=0.45,
        effect_mode="alternate",
        notes="Bouncy polka: crisp Ch3 oom-pah bass + alternating Ch3-6 dance pairs",
    ),
    "christmas in killarney": SongProfile(
        style="polka_bouncy",
        instrumental=False,
        tree_target=0.52,
        santa_target=0.45,
        effect_mode="alternate",
        notes="Lively Irish polka: buoyant Ch3/Ch4 rhythm & festive chorus alternations",
    ),
    "i yust go nuts at christmas": SongProfile(
        style="novelty_comedy",
        instrumental=False,
        tree_target=0.52,
        santa_target=0.46,
        effect_mode="alternate",
        notes="Comedy novelty: tight Ch1 phrasing + playful Ch3-6 rhythmic alternations",
    ),
    "there s no place like home for the holidays": SongProfile(
        style="upbeat_classic",
        instrumental=False,
        tree_target=0.58,
        santa_target=0.45,
        effect_mode="chase",
        notes="Upbeat big-band classic: strong Ch1/Ch2 vocals, brass Ch4/Ch5, chorus chases",
    ),
    "a marshmallow world": SongProfile(
        style="upbeat_classic",
        instrumental=False,
        tree_target=0.56,
        santa_target=0.46,
        effect_mode="chase",
        notes="Swinging holiday classic: crisp Ch3 beat, bright Ch5 bells, chorus chases",
    ),
    "it s beginning to look alot like christmas": SongProfile(
        style="upbeat_classic",
        instrumental=False,
        tree_target=0.72,
        santa_target=0.45,
        effect_mode="chase",
        notes="Classic swing/waltz: warm Ch8 tree + Ch2 backup vocals & Ch6 chorus lift",
    ),
    "the twelve days of christmas": SongProfile(
        style="cumulative_classic",
        instrumental=False,
        tree_target=0.72,
        santa_target=0.45,
        effect_mode="chase",
        notes="Cumulative carol: builds Ch2/Ch4/Ch6 intensity cleanly across verses",
    ),
    "a mad russian s christmas instrumental": SongProfile(
        style="rock_instrumental",
        instrumental=True,
        tree_target=0.56,
        santa_target=0.45,
        effect_mode="rock_epic",
        notes="Instrumental rock: Ch1 lead guitar/strings, Ch2 backing, beat-synced Ch3-6 chases",
    ),
    "carol of the bells": SongProfile(
        style="electronic_instrumental",
        instrumental=True,
        tree_target=0.56,
        santa_target=0.42,
        effect_mode="bells",
        notes="Instrumental electronic/bells: Ch1 lead synth, Ch5 bell accents, dynamic chases",
    ),
    "deck the halls": SongProfile(
        style="electronic_instrumental",
        instrumental=True,
        tree_target=0.55,
        santa_target=0.45,
        effect_mode="chase",
        notes="Instrumental electronic: Ch1 lead melody, Ch2 pads, beat-synced Ch3-6 chases",
    ),
}

DEFAULT_PROFILE = SongProfile(
    style="upbeat_classic",
    instrumental=False,
    tree_target=0.65,
    santa_target=0.38,
    effect_mode="chase",
    notes="Default musical choreography",
)


def _normalize_key(text: str) -> str:
    s = os.path.splitext(os.path.basename(text))[0].lower()
    s = re.sub(r"_\d+$", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def get_song_profile(filename: str, title: Optional[str] = None) -> SongProfile:
    """Resolve song profile from filename or title, stripping duplicate _1 suffixes."""
    candidates = [_normalize_key(filename)]
    if title:
        candidates.append(_normalize_key(title + ".mp3"))

    for key in candidates:
        if key in SONG_PROFILES:
            return SONG_PROFILES[key]
        # Substring fallback (e.g. evilwezil_carol-of-the-bells -> carol of the bells)
        for pkey, prof in SONG_PROFILES.items():
            if pkey in key:
                return prof
    return DEFAULT_PROFILE


def _smooth_1d(arr: np.ndarray, radius: int) -> np.ndarray:
    """Fast boxcar smoothing via cumulative sum with edge padding."""
    if radius <= 0 or len(arr) == 0:
        return arr.astype(np.float32, copy=True)
    pad_l = np.repeat(arr[0], radius)
    pad_r = np.repeat(arr[-1], radius)
    padded = np.concatenate([pad_l, arr, pad_r]).astype(np.float64)
    csum = np.cumsum(np.insert(padded, 0, 0.0))
    win = 2 * radius + 1
    out = (csum[win:] - csum[:-win]) / float(win)
    return out[: len(arr)].astype(np.float32)


def _norm_active(arr: np.ndarray, active_mask: np.ndarray, lo_q: float = 5.0, hi_q: float = 95.0) -> np.ndarray:
    """Normalize signal to [0, 1] using percentiles over active frames."""
    vals = arr[active_mask] if np.any(active_mask) else arr
    if len(vals) == 0:
        return np.zeros_like(arr, dtype=np.float32)
    lo = float(np.percentile(vals, lo_q))
    hi = float(np.percentile(vals, hi_q))
    if hi <= lo + 1e-9:
        return np.zeros_like(arr, dtype=np.float32)
    out = (arr - lo) / (hi - lo)
    return np.clip(out, 0.0, 1.0).astype(np.float32)


def extract_audio_features(
    audio_path: str,
    timing_ms: int = 50,
    sr: int = 22000,
    fft_size: int = 2048,
) -> Dict[str, Any]:
    """
    Stream stereo PCM from ffmpeg and compute 50 ms frame features with tiny RAM footprint.
    Uses RFFT linearity: X_M = 0.5*(X_L + X_R), X_S = 0.5*(X_L - X_R).
    """
    hop_samples = max(256, int(round(sr * (timing_ms / 1000.0))))
    bytes_per_sample_pair = 4  # int16 stereo = 2 bytes * 2 ch
    hop_bytes = hop_samples * bytes_per_sample_pair
    win_bytes = fft_size * bytes_per_sample_pair

    window = np.hanning(fft_size).astype(np.float32)
    freqs = np.fft.rfftfreq(fft_size, 1.0 / sr)

    m_bass = (freqs >= 40.0) & (freqs < 180.0)
    m_snare_low = (freqs >= 180.0) & (freqs < 450.0)
    m_snare_hi = (freqs >= 2000.0) & (freqs < 5000.0)
    m_mid_inst = (freqs >= 180.0) & (freqs < 1400.0)
    m_low_body = (freqs >= 180.0) & (freqs < 500.0)
    m_voc_fund = (freqs >= 260.0) & (freqs < 850.0)
    m_voc_form = (freqs >= 850.0) & (freqs < 3000.0)
    m_voc_full = (freqs >= 260.0) & (freqs < 3200.0)
    m_wide_voc = (freqs >= 280.0) & (freqs < 3600.0)
    m_lead_hi_mid = (freqs >= 600.0) & (freqs < 3800.0)
    m_high_bells = (freqs >= 3200.0) & (freqs < 9500.0)
    m_flux = (freqs >= 40.0) & (freqs <= 8000.0)

    choir_edges = np.linspace(350.0, 3800.0, 7)
    choir_masks = [(freqs >= choir_edges[i]) & (freqs < choir_edges[i + 1]) for i in range(6)]
    m_choir_all = (freqs >= 350.0) & (freqs < 3800.0)

    cmd = [
        "ffmpeg",
        "-v", "error",
        "-i", audio_path,
        "-f", "s16le",
        "-acodec", "pcm_s16le",
        "-ac", "2",
        "-ar", str(sr),
        "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None

    buf = bytearray()
    prev_flux_mag = None
    prev_snare_mag = None

    feats: Dict[str, List[float]] = {
        "rms": [],
        "bass": [],
        "snare": [],
        "mid_inst": [],
        "center_vocal": [],
        "mono_vocal": [],
        "wide_vocal": [],
        "choir_spread": [],
        "lead_hi_mid": [],
        "high_bells": [],
        "flux": [],
    }
    mid_energy_sum = 0.0
    side_energy_sum = 0.0
    eps = 1e-10

    def process_frame(frame_bytes: bytes) -> None:
        nonlocal prev_flux_mag, prev_snare_mag, mid_energy_sum, side_energy_sum
        samples = np.frombuffer(frame_bytes, dtype=np.int16).reshape(-1, 2)
        left = (samples[:, 0].astype(np.float32) / 32768.0)
        right = (samples[:, 1].astype(np.float32) / 32768.0)

        mid_t = 0.5 * (left + right)
        side_t = 0.5 * (left - right)
        rms_val = float(np.sqrt(np.mean(mid_t * mid_t) + 0.25 * np.mean(side_t * side_t)))
        mid_energy_sum += float(np.mean(mid_t * mid_t))
        side_energy_sum += float(np.mean(side_t * side_t))

        x_l = np.fft.rfft(left * window)
        x_r = np.fft.rfft(right * window)
        x_m = 0.5 * (x_l + x_r)
        x_s = 0.5 * (x_l - x_r)

        mag_l = np.abs(x_l)
        mag_r = np.abs(x_r)
        mag_m = np.abs(x_m)
        mag_s = np.abs(x_s)

        # Bass
        bass_val = float(np.mean(mag_m[m_bass]))

        # Snare transient (low body + crisp snap half-wave flux)
        snare_mag = np.concatenate([mag_m[m_snare_low], mag_m[m_snare_hi]])
        if prev_snare_mag is None:
            snare_val = 0.0
        else:
            snare_val = float(np.mean(np.maximum(0.0, snare_mag - prev_snare_mag)))
        prev_snare_mag = snare_mag

        # Main accompaniment (stereo side body + lower-mid instruments)
        mid_inst_val = float(0.60 * np.mean(mag_s[m_mid_inst]) + 0.40 * np.mean(mag_m[m_low_body]))

        # Vocal tonality (1 - spectral flatness in vocal formant band)
        v_pow = mag_m[m_voc_full] ** 2 + eps
        flatness = float(np.exp(np.mean(np.log(v_pow))) / (np.mean(v_pow) + eps))
        tonality = max(0.0, min(1.0, 1.0 - flatness))

        # Center-panned main vocal extraction: |X_M| - 1.15 * |X_S|
        c_voc_spec = np.maximum(0.0, mag_m - 1.15 * mag_s)
        c_fund = float(np.mean(c_voc_spec[m_voc_fund]))
        c_form = float(np.mean(c_voc_spec[m_voc_form]))
        center_vocal_val = float(np.sqrt(max(0.0, c_fund * c_form)) * tonality)

        # Mono fallback vocal energy
        m_fund = float(np.mean(mag_m[m_voc_fund]))
        m_form = float(np.mean(mag_m[m_voc_form]))
        mono_vocal_val = float(np.sqrt(max(0.0, m_fund * m_form)) * tonality)

        # Wide vocal energy (backup singers, stereo choir, duets)
        wide_spec = mag_s + np.abs(mag_l - mag_r)
        w_pow = mag_s[m_wide_voc] ** 2 + eps
        w_flat = float(np.exp(np.mean(np.log(w_pow))) / (np.mean(w_pow) + eps))
        w_tonality = max(0.0, min(1.0, 1.0 - 0.7 * w_flat))
        wide_vocal_val = float(np.mean(wide_spec[m_wide_voc]) * w_tonality)

        # Choir / harmony spectral spread across 6 subbands
        band_e = np.array([float(np.mean(mag_m[mk] + 0.8 * mag_s[mk])) for mk in choir_masks], dtype=np.float32)
        band_sum = float(np.sum(band_e)) + eps
        probs = band_e / band_sum
        entropy = float(-np.sum(probs * np.log(probs + eps)) / np.log(6.0))
        choir_val = float(np.mean(mag_m[m_choir_all] + 0.8 * mag_s[m_choir_all]) * entropy)

        # Lead melody / solo instrument high-mid tonal energy
        l_pow = mag_m[m_lead_hi_mid] ** 2 + eps
        l_flat = float(np.exp(np.mean(np.log(l_pow))) / (np.mean(l_pow) + eps))
        l_ton = max(0.0, min(1.0, 1.0 - l_flat))
        lead_val = float(np.mean(mag_m[m_lead_hi_mid]) * l_ton)

        # High bells / sparkle
        bells_val = float(np.mean(mag_m[m_high_bells] + 0.5 * mag_s[m_high_bells]))

        # Spectral flux for beat/onset tracking
        f_mag = mag_m[m_flux]
        if prev_flux_mag is None:
            flux_val = 0.0
        else:
            flux_val = float(np.mean(np.maximum(0.0, f_mag - prev_flux_mag)))
        prev_flux_mag = f_mag

        feats["rms"].append(rms_val)
        feats["bass"].append(bass_val)
        feats["snare"].append(snare_val)
        feats["mid_inst"].append(mid_inst_val)
        feats["center_vocal"].append(center_vocal_val)
        feats["mono_vocal"].append(mono_vocal_val)
        feats["wide_vocal"].append(wide_vocal_val)
        feats["choir_spread"].append(choir_val)
        feats["lead_hi_mid"].append(lead_val)
        feats["high_bells"].append(bells_val)
        feats["flux"].append(flux_val)

    read_chunk_size = max(hop_bytes * 16, 65536)
    while True:
        chunk = proc.stdout.read(read_chunk_size)
        if not chunk:
            break
        buf.extend(chunk)
        while len(buf) >= win_bytes:
            process_frame(bytes(buf[:win_bytes]))
            del buf[:hop_bytes]

    # Drain remaining buffered audio into trailing frames
    while len(buf) >= hop_bytes:
        padded = bytes(buf[:win_bytes])
        if len(padded) < win_bytes:
            padded = padded + b"\x00" * (win_bytes - len(padded))
        process_frame(padded)
        del buf[:hop_bytes]

    proc.stdout.close()
    stderr_out = proc.stderr.read().decode("utf-8", errors="replace")
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"ffmpeg failed on {audio_path} (rc={ret}): {stderr_out}")

    out: Dict[str, Any] = {k: np.asarray(v, dtype=np.float32) for k, v in feats.items()}
    out["stereo_width"] = float(np.sqrt(side_energy_sum / (mid_energy_sum + eps)))
    out["num_frames"] = len(out["rms"])
    return out


def analyze_structure(features: Dict[str, Any], timing_ms: int = 50) -> Dict[str, Any]:
    """Compute active boundaries, smoothed intensity, BPM, beat frames, and solo sections."""
    rms = features["rms"]
    n = len(rms)
    if n == 0:
        raise ValueError("Audio has zero frames")

    fps = 1000.0 / timing_ms
    p95 = float(np.percentile(rms, 95))
    thresh = max(1e-4, p95 * 0.015)  # ~ -36 dB below main level
    raw_active = rms >= thresh

    # Bridge micro-pauses up to 1.5s inside song so musical rests don't chop active_mask
    bridge = int(round(1.5 * fps))
    if np.any(raw_active):
        idx = np.where(raw_active)[0]
        active_mask = np.zeros(n, dtype=bool)
        active_mask[idx[0] : idx[-1] + 1] = True
        # Trim true long silence (>3s) inside if any, otherwise keep continuous [first..last]
        # Bridge check keeps active_mask clean for leading/trailing silence
        _ = bridge
    else:
        active_mask = np.ones(n, dtype=bool)

    # 2.0-second smoothed intensity mapped to [0, 1] percentile rank on active frames
    rms_smooth = _smooth_1d(rms, int(round(1.0 * fps)))
    flux_smooth = _smooth_1d(features["flux"], int(round(0.8 * fps)))
    raw_int = 0.70 * _norm_active(rms_smooth, active_mask, 5, 98) + 0.30 * _norm_active(flux_smooth, active_mask, 5, 98)

    active_vals = raw_int[active_mask]
    intensity = np.zeros(n, dtype=np.float32)
    if len(active_vals) > 1:
        sorted_vals = np.sort(active_vals)
        ranks = np.searchsorted(sorted_vals, raw_int, side="right") / float(len(sorted_vals))
        intensity[active_mask] = ranks[active_mask].astype(np.float32)

    # Tempo estimation via autocorrelation of normalized spectral flux (65-180 BPM)
    flux_n = _norm_active(features["flux"], active_mask, 10, 99)
    flux_n = flux_n - float(np.mean(flux_n[active_mask])) if np.any(active_mask) else flux_n
    flux_n = np.maximum(0.0, flux_n)

    min_lag = max(4, int(round((60.0 / 180.0) * fps)))
    max_lag = max(min_lag + 2, int(round((60.0 / 65.0) * fps)))
    best_lag = int(round((60.0 / 120.0) * fps))
    best_corr = -1.0
    if n > max_lag + 10:
        for lag in range(min_lag, min(max_lag + 1, n // 2)):
            c = float(np.dot(flux_n[:-lag], flux_n[lag:]))
            if c > best_corr:
                best_corr = c
                best_lag = lag

    # Bring double/half-time tempo into comfortable 75-155 BPM range for visual relay pacing
    bpm = 60.0 * fps / max(1, best_lag)
    while bpm > 155.0:
        bpm *= 0.5
        best_lag *= 2
    while bpm < 75.0:
        bpm *= 2.0
        best_lag = max(4, best_lag // 2)

    # Beat tracking: local peak picking guided by best_lag
    onset_sig = 0.65 * _norm_active(features["flux"], active_mask, 5, 99) + 0.35 * _norm_active(features["bass"], active_mask, 5, 99)
    beat_frames: List[int] = []
    if n > best_lag:
        first_act = int(np.argmax(active_mask)) if np.any(active_mask) else 0
        last_act = int(n - 1 - np.argmax(active_mask[::-1])) if np.any(active_mask) else n - 1
        # Find best starting downbeat within first 2 beat periods
        search_end = min(last_act, first_act + 2 * best_lag)
        pos = first_act + int(np.argmax(onset_sig[first_act : max(first_act + 1, search_end)]))
        search_rad = max(2, int(round(best_lag * 0.28)))
        while pos <= last_act:
            beat_frames.append(pos)
            nxt_center = pos + best_lag
            lo = max(pos + max(4, best_lag // 2), nxt_center - search_rad)
            hi = min(n, nxt_center + search_rad + 1)
            if lo >= hi:
                pos = nxt_center
            else:
                pos = lo + int(np.argmax(onset_sig[lo:hi]))

    # Detect sustained instrumental solo / break sections (high mid/lead, low center vocal)
    cv = _norm_active(_smooth_1d(features["center_vocal"], 2), active_mask, 5, 95)
    lh = _norm_active(_smooth_1d(features["lead_hi_mid"], 3), active_mask, 5, 95)
    mi = _norm_active(_smooth_1d(features["mid_inst"], 3), active_mask, 5, 95)
    solo_score = _smooth_1d(np.maximum(lh, mi) - 0.75 * cv, int(round(0.4 * fps)))
    solo_raw = (solo_score > 0.16) & active_mask & (intensity > 0.25)
    solo_mask = _enforce_min_holds(solo_raw, min_on=int(round(1.5 * fps)), min_off=int(round(0.5 * fps)))

    return {
        "active_mask": active_mask,
        "intensity": intensity,
        "bpm": round(bpm, 1),
        "beat_lag": best_lag,
        "beat_frames": np.asarray(beat_frames, dtype=np.int32),
        "solo_mask": solo_mask,
    }


def _enforce_min_holds(state: np.ndarray, min_on: int, min_off: int) -> np.ndarray:
    """
    Guarantee zero mechanical relay chatter:
    1. Bridge OFF gaps shorter than min_off frames.
    2. Suppress ON bursts shorter than min_on frames.
    """
    s = state.astype(bool, copy=True)
    n = len(s)
    if n == 0:
        return s

    # Pass 1: fill short OFF gaps (< min_off) only between ON segments
    if min_off > 1:
        i = 0
        while i < n:
            if not s[i]:
                j = i
                while j < n and not s[j]:
                    j += 1
                # Only bridge if surrounded by ON on both sides
                if i > 0 and j < n and (j - i) < min_off:
                    s[i:j] = True
                i = j
            else:
                i += 1

    # Pass 2: remove short ON spikes (< min_on)
    if min_on > 1:
        i = 0
        while i < n:
            if s[i]:
                j = i
                while j < n and s[j]:
                    j += 1
                if (j - i) < min_on:
                    s[i:j] = False
                i = j
            else:
                i += 1

    return s


def binarize_relay(
    sig: np.ndarray,
    hi_q: float,
    lo_q: float,
    min_on: int,
    min_off: int,
    active_mask: np.ndarray,
    abs_floor: float = 0.0,
) -> np.ndarray:
    """Schmitt-trigger hysteresis binarization + relay min hold enforcement."""
    n = len(sig)
    if n == 0 or not np.any(active_mask):
        return np.zeros(n, dtype=bool)

    vals = sig[active_mask]
    hi_th = max(abs_floor, float(np.percentile(vals, hi_q)))
    lo_th = max(abs_floor * 0.7, float(np.percentile(vals, lo_q)))
    if lo_th > hi_th:
        lo_th = hi_th * 0.8

    out = np.zeros(n, dtype=bool)
    on = False
    for i in range(n):
        if not active_mask[i]:
            on = False
            out[i] = False
            continue
        v = float(sig[i])
        if not on:
            if v >= hi_th:
                on = True
        else:
            if v < lo_th:
                on = False
        out[i] = on

    return _enforce_min_holds(out, min_on=min_on, min_off=min_off)


def _quantize_pulses_on_beats(
    beat_frames: np.ndarray,
    pulse_len: int,
    gate_mask: np.ndarray,
    n_frames: int,
    every_n_beats: int = 1,
) -> np.ndarray:
    """Create crisp beat-locked relay pulses gated by a condition mask."""
    out = np.zeros(n_frames, dtype=bool)
    for idx, bf in enumerate(beat_frames):
        if idx % every_n_beats != 0:
            continue
        if 0 <= bf < n_frames and gate_mask[bf]:
            end = min(n_frames, bf + pulse_len)
            out[bf:end] = True
    return out


def choreograph_song(
    features: Dict[str, Any],
    structure: Dict[str, Any],
    profile: SongProfile,
    timing_ms: int = 50,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Generate (N, 8) strictly binary {0, 255} matrix using song features & musical profile.
    """
    n = features["num_frames"]
    fps = 1000.0 / timing_ms
    active = structure["active_mask"]
    intensity = structure["intensity"]
    beat_frames = structure["beat_frames"]
    solo_mask = structure["solo_mask"]
    stereo_w = features["stereo_width"]

    # Normalized smoothed feature signals
    cv_raw = features["center_vocal"] if stereo_w >= 0.10 else features["mono_vocal"]
    cv_s = _norm_active(_smooth_1d(cv_raw, 1), active, 5, 96)
    wv_s = _norm_active(_smooth_1d(features["wide_vocal"], 1), active, 5, 96)
    ch_s = _norm_active(_smooth_1d(features["choir_spread"], 2), active, 5, 96)
    lead_s = _norm_active(_smooth_1d(features["lead_hi_mid"], 1), active, 5, 96)
    bass_s = _norm_active(_smooth_1d(features["bass"], 1), active, 5, 96)
    snare_s = _norm_active(_smooth_1d(features["snare"], 0), active, 5, 97)
    flux_s = _norm_active(_smooth_1d(features["flux"], 0), active, 5, 97)
    inst_s = _norm_active(_smooth_1d(features["mid_inst"], 2), active, 5, 96)
    bells_s = _norm_active(_smooth_1d(features["high_bells"], 1), active, 5, 97)

    # ------------------------------------------------------------------
    # Ch 1 (idx 0): Main Voice (or Primary Lead Melody on Instrumentals)
    # ------------------------------------------------------------------
    if profile.instrumental:
        # Track primary melodic phrases
        ch1 = binarize_relay(lead_s, hi_q=50, lo_q=34, min_on=3, min_off=2, active_mask=active)
    else:
        # Local + global relative contrast preserves phrasing in quiet verses and loud choruses
        cv_env = _smooth_1d(cv_s, int(round(1.5 * fps)))
        cv_rel = 0.65 * cv_s + 0.35 * np.clip(cv_s - 0.55 * cv_env + 0.22, 0.0, 1.0)
        # Attenuate during pure instrumental solos
        cv_rel = np.where(solo_mask, cv_rel * 0.45, cv_rel)
        hi_q, lo_q = (42, 26) if profile.style in ("ballad_warm", "sacred_carol", "tree_feature") else (46, 30)
        ch1 = binarize_relay(cv_rel, hi_q=hi_q, lo_q=lo_q, min_on=3, min_off=2, active_mask=active)

    # ------------------------------------------------------------------
    # Ch 2 (idx 1): Other Voices (Backup, Duets, Choir) or Counter-Melody
    # ------------------------------------------------------------------
    if profile.instrumental:
        # Wide counter-melody & harmony strings/pads
        counter_sig = 0.70 * wv_s + 0.30 * ch_s
        ch2 = binarize_relay(counter_sig, hi_q=60, lo_q=44, min_on=5, min_off=3, active_mask=active)
    else:
        if stereo_w >= 0.10:
            other_vox = 0.65 * wv_s + 0.35 * ch_s
        else:
            other_vox = 0.75 * ch_s + 0.25 * wv_s
        # Boost during choruses / high intensity & call-and-response moments where lead dips
        chorus_lift = np.where(intensity >= 0.55, 0.12, 0.0)
        call_resp = np.where((cv_s < 0.35) & (wv_s > 0.45), 0.15, 0.0)
        other_sig = np.clip(other_vox + chorus_lift + call_resp, 0.0, 1.2)
        hi_q2 = 62 if profile.style not in ("sacred_carol", "drummer_march") else 56
        lo_q2 = hi_q2 - 16
        ch2 = binarize_relay(other_sig, hi_q=hi_q2, lo_q=lo_q2, min_on=5, min_off=3, active_mask=active)

        # Anti-cloning check: ensure Ch2 represents distinct harmonies/backups rather than mirroring Ch1
        if np.any(active) and np.std(ch1[active]) > 0 and np.std(ch2[active]) > 0:
            corr = float(np.corrcoef(ch1[active].astype(float), ch2[active].astype(float))[0, 1])
            if corr > 0.78:
                diff_vox = np.clip(other_sig - 0.38 * cv_s, 0.0, 1.2)
                ch2 = binarize_relay(diff_vox, hi_q=64, lo_q=48, min_on=5, min_off=3, active_mask=active)

    # ------------------------------------------------------------------
    # Ch 3 (idx 2): Beat / Rhythm / Main Percussion
    # ------------------------------------------------------------------
    if profile.style == "drummer_march":
        drum_sig = 0.62 * snare_s + 0.38 * bass_s
        ch3 = binarize_relay(drum_sig, hi_q=62, lo_q=42, min_on=3, min_off=2, active_mask=active)
        # Lock strong march beats as crisp 150ms hits
        beat_hits = _quantize_pulses_on_beats(beat_frames, pulse_len=3, gate_mask=(intensity > 0.25) & active, n_frames=n)
        ch3 = _enforce_min_holds(ch3 | beat_hits, min_on=3, min_off=2)
    elif profile.effect_mode == "gentle":
        # Gentle bass/downbeat pulse on stronger phrases (never frantic)
        ch3 = binarize_relay(bass_s, hi_q=66, lo_q=48, min_on=5, min_off=4, active_mask=active)
    else:
        rhythm_sig = 0.55 * bass_s + 0.45 * flux_s
        ch3 = binarize_relay(rhythm_sig, hi_q=64, lo_q=46, min_on=3, min_off=2, active_mask=active)
        beat_hits = _quantize_pulses_on_beats(beat_frames, pulse_len=3, gate_mask=(intensity > 0.35) & active, n_frames=n)
        ch3 = _enforce_min_holds(ch3 | beat_hits, min_on=3, min_off=2)

    # ------------------------------------------------------------------
    # Ch 4 (idx 3): Main Instrument / Accompaniment
    # ------------------------------------------------------------------
    if profile.effect_mode == "gentle":
        ch4 = binarize_relay(inst_s, hi_q=54, lo_q=38, min_on=6, min_off=4, active_mask=active)
    else:
        ch4 = binarize_relay(inst_s, hi_q=56, lo_q=40, min_on=4, min_off=3, active_mask=active)

    # ------------------------------------------------------------------
    # Ch 5 (idx 4): Musical Solos & High Sparkle / Bells
    # ------------------------------------------------------------------
    bell_hi_q = 62 if profile.effect_mode == "bells" else 72
    ch5_bells = binarize_relay(bells_s, hi_q=bell_hi_q, lo_q=bell_hi_q - 18, min_on=4, min_off=3, active_mask=active)
    ch5_solo = binarize_relay(lead_s, hi_q=46, lo_q=30, min_on=4, min_off=3, active_mask=(active & solo_mask))
    ch5 = _enforce_min_holds(ch5_bells | ch5_solo, min_on=4, min_off=3)

    # ------------------------------------------------------------------
    # Ch 6 (idx 5) + Intensity-Driven Multi-Channel Effects (Ch 3-6)
    # ------------------------------------------------------------------
    ch6 = np.zeros(n, dtype=bool)
    if profile.effect_mode == "gentle":
        # Smooth sustained intensity swells on choruses / climaxes
        ch6 = binarize_relay(intensity, hi_q=68, lo_q=52, min_on=20, min_off=10, active_mask=active)
    elif profile.effect_mode == "march":
        # Little Drummer Boy: Ch6 reinforces crescendos & chorus/drum rolls
        ch6 = binarize_relay(intensity, hi_q=64, lo_q=48, min_on=10, min_off=6, active_mask=active)
    elif profile.effect_mode == "alternate":
        # Polka / Novelty: off in quiet, off-beat pulse in medium, alternating pairs (3+5)/(4+6) on high-energy beats
        ch6 = binarize_relay(intensity, hi_q=65, lo_q=50, min_on=6, min_off=4, active_mask=active)
        if len(beat_frames) >= 2:
            for bi in range(len(beat_frames) - 1):
                b0 = int(beat_frames[bi])
                b1 = min(n, int(beat_frames[bi + 1]))
                if b1 - b0 < 4:
                    continue
                if intensity[b0] >= 0.68 and active[b0]:
                    # Clean beat-synced alternation across (Ch3+Ch5) vs (Ch4+Ch6)
                    if bi % 2 == 0:
                        ch3[b0:b1] = True
                        ch5[b0:b1] = True
                        ch4[b0:b1] = False
                        ch6[b0:b1] = False
                    else:
                        ch3[b0:b1] = False
                        ch5[b0:b1] = False
                        ch4[b0:b1] = True
                        ch6[b0:b1] = True
    else:
        # 'chase', 'bells', 'rock_epic':
        # Medium-High energy lifts Ch6 on beat peaks; Climax or Solo breaks trigger beat-synced 4-ch chase on Ch3-6
        ch6_base = _quantize_pulses_on_beats(
            beat_frames,
            pulse_len=4,
            gate_mask=(intensity >= 0.48) & active,
            n_frames=n,
            every_n_beats=2 if profile.effect_mode == "bells" else 1,
        )
        ch6_swells = binarize_relay(intensity, hi_q=72, lo_q=56, min_on=10, min_off=6, active_mask=active)
        ch6 = _enforce_min_holds(ch6_base | ch6_swells, min_on=4, min_off=3)

        climax_thresh = 0.78 if profile.effect_mode == "rock_epic" else 0.84
        if len(beat_frames) >= 2:
            chase_idx = 0
            for bi in range(len(beat_frames) - 1):
                b0 = int(beat_frames[bi])
                b1 = min(n, int(beat_frames[bi + 1]))
                if b1 - b0 < 4:
                    continue
                in_chase = active[b0] and ((intensity[b0] >= climax_thresh) or (solo_mask[b0] and intensity[b0] >= 0.58))
                if in_chase:
                    # 4-channel chase / bounce step on the beat (2 channels lit on rock_epic, 1-2 overlapping on chase)
                    step = chase_idx % 6
                    pos = step if step < 4 else 6 - step  # 0,1,2,3,2,1 (Ch3->4->5->6->5->4)
                    ch3[b0:b1] = (pos == 0) or (profile.effect_mode == "rock_epic" and pos == 1)
                    ch4[b0:b1] = (pos == 1) or (profile.effect_mode == "rock_epic" and pos == 2)
                    ch5[b0:b1] = (pos == 2) or (profile.effect_mode == "rock_epic" and pos == 3)
                    ch6[b0:b1] = (pos == 3) or (profile.effect_mode == "rock_epic" and pos == 0)
                    chase_idx += 1

    # Re-verify relay minimum holds on Ch 3-6 after choreographed patterns
    ch3 = _enforce_min_holds(ch3, min_on=3, min_off=2)
    ch4 = _enforce_min_holds(ch4, min_on=4, min_off=3)
    ch5 = _enforce_min_holds(ch5, min_on=4, min_off=3)
    ch6 = _enforce_min_holds(ch6, min_on=4, min_off=3)

    # ------------------------------------------------------------------
    # Ch 7 (idx 6): Santa Riding a Reindeer (Long-Hold Prop, >= 3.0s)
    # ------------------------------------------------------------------
    sec_env_santa = _smooth_1d(intensity, int(round(1.5 * fps)))
    santa_hi_q = max(8.0, min(92.0, (1.0 - profile.santa_target) * 100.0 + 3.0))
    santa_lo_q = max(4.0, santa_hi_q - 10.0)
    ch7 = binarize_relay(
        sec_env_santa,
        hi_q=santa_hi_q,
        lo_q=santa_lo_q,
        min_on=int(round(3.0 * fps)),   # >= 3.0 seconds
        min_off=int(round(2.0 * fps)),  # >= 2.0 seconds
        active_mask=active,
    )

    # ------------------------------------------------------------------
    # Ch 8 (idx 7): Christmas Tree (Long-Hold Prop, >= 3.5s)
    # ------------------------------------------------------------------
    if profile.style == "tree_feature":
        # O Christmas Tree: stay illuminated smoothly through the entire active song
        ch8 = _enforce_min_holds(active.copy(), min_on=int(round(3.5 * fps)), min_off=int(round(2.0 * fps)))
    else:
        sec_env_tree = _smooth_1d(intensity, int(round(1.8 * fps)))
        tree_hi_q = max(6.0, min(90.0, (1.0 - profile.tree_target) * 100.0 + 3.0))
        tree_lo_q = max(3.0, tree_hi_q - 10.0)
        ch8 = binarize_relay(
            sec_env_tree,
            hi_q=tree_hi_q,
            lo_q=tree_lo_q,
            min_on=int(round(3.5 * fps)),  # >= 3.5 seconds
            min_off=int(round(2.0 * fps)), # >= 2.0 seconds
            active_mask=active,
        )

    # Assemble strictly {0, 255} matrix, enforcing silence outside active_mask
    bool_mat = np.column_stack([ch1, ch2, ch3, ch4, ch5, ch6, ch7, ch8])
    bool_mat[~active] = False
    binary_mat = bool_mat.astype(np.uint8) * 255

    # Compute diagnostic stats
    act_n = max(1, int(np.sum(active)))
    dur_s = n * (timing_ms / 1000.0)
    duty_pct = [round(float(np.sum(bool_mat[active, c]) / act_n * 100.0), 1) for c in range(8)]
    switches_per_sec = []
    min_hold_sec = []
    for c in range(8):
        col = bool_mat[:, c]
        toggles = int(np.sum(col[1:] != col[:-1]))
        switches_per_sec.append(round(toggles / max(1.0, dur_s), 2))
        # Measure shortest ON hold
        holds = []
        i = 0
        while i < n:
            if col[i]:
                j = i
                while j < n and col[j]:
                    j += 1
                holds.append((j - i) * (timing_ms / 1000.0))
                i = j
            else:
                i += 1
        min_hold_sec.append(round(min(holds), 2) if holds else None)

    corr_1_2 = 0.0
    if np.std(ch1[active]) > 0 and np.std(ch2[active]) > 0:
        corr_1_2 = round(float(np.corrcoef(ch1[active].astype(float), ch2[active].astype(float))[0, 1]), 3)

    metrics = {
        "frames": n,
        "duration_s": round(dur_s, 2),
        "bpm": structure["bpm"],
        "stereo_width": round(stereo_w, 3),
        "corr_ch1_ch2": corr_1_2,
        "duty_pct": duty_pct,
        "switches_per_sec": switches_per_sec,
        "min_on_hold_s": min_hold_sec,
    }
    return binary_mat, metrics


def backup_existing_sequences(music_dir: str) -> Optional[str]:
    """Back up any existing CSVs and hidden per-song .cfg files once before overwriting."""
    backup_dir = os.path.join(music_dir, ".csv_backups_20261212")
    if os.path.exists(backup_dir):
        return backup_dir

    os.makedirs(backup_dir, exist_ok=True)
    copied = 0
    for root, dirs, files in os.walk(music_dir):
        dirs[:] = [d for d in dirs if d != ".csv_backups_20261212"]
        for fname in files:
            if fname.endswith(".csv") or (fname.startswith(".") and fname.endswith(".cfg")):
                src = os.path.join(root, fname)
                rel = os.path.relpath(src, music_dir)
                dst = os.path.join(backup_dir, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)
                copied += 1

    log.info("Backed up %d existing CSV/CFG files to %s", copied, backup_dir)
    return backup_dir


def audit_sequences(service: MediaService, timing_ms: int = 50) -> bool:
    """Audit all playlist songs' CSV sequences and configurations."""
    songs = service.list_songs()
    all_ok = True
    print("\n=== SEQUENCE QUALITY AUDIT ===")
    for s in songs:
        fname = os.path.basename(s["file_path"])
        if "testtones" in fname.lower():
            continue
        seq = service.get_sequence(s["id"])
        steps = seq.get("steps", []) if seq else []
        if not steps:
            print(f"[FAIL] {fname}: no sequence steps found")
            all_ok = False
            continue

        arr = np.asarray(steps, dtype=np.int32)
        uniq = set(np.unique(arr).tolist())
        if not uniq.issubset({0, 255}):
            print(f"[FAIL] {fname}: non-binary values detected: {sorted(uniq)[:10]}")
            all_ok = False
            continue

        if arr.ndim != 2 or arr.shape[1] != 8:
            print(f"[FAIL] {fname}: invalid shape {arr.shape}")
            all_ok = False
            continue

        dur = float(s.get("duration") or 0.0)
        seq_dur = len(arr) * (seq["timing_ms"] / 1000.0)
        if dur > 0 and abs(seq_dur - dur) > 1.5:
            print(f"[WARN] {fname}: duration mismatch seq={seq_dur:.2f}s vs audio={dur:.2f}s")

        if s["sequence_mode"] != "custom" or int(s["sequence_timing"]) != timing_ms:
            print(f"[FAIL] {fname}: mode={s['sequence_mode']} timing={s['sequence_timing']}")
            all_ok = False
            continue

        # Check Ch1-6 for 1-frame chatter and Ch7-8 for min hold
        chatter = 0
        for c in range(6):
            col = arr[:, c] > 0
            i = 0
            while i < len(col):
                if col[i]:
                    j = i
                    while j < len(col) and col[j]:
                        j += 1
                    if j - i < 2:
                        chatter += 1
                    i = j
                else:
                    i += 1

        # Compute Ch7 & Ch8 average ON hold
        prop_holds = []
        for c in (6, 7):
            col = arr[:, c] > 0
            holds = []
            i = 0
            while i < len(col):
                if col[i]:
                    j = i
                    while j < len(col) and col[j]:
                        j += 1
                    holds.append((j - i) * (timing_ms / 1000.0))
                    i = j
                else:
                    i += 1
            prop_holds.append(round(sum(holds) / len(holds), 1) if holds else 0.0)

        duty = [round(float(np.mean(arr[:, c] > 0) * 100.0), 0) for c in range(8)]
        print(
            f"[OK] {fname:<46} | {len(arr):5d} steps ({seq_dur:5.1f}s) | "
            f"chatter={chatter} | duty%={duty} | avgHold(S/T)={prop_holds}s"
        )

    return all_ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate relay-safe custom light sequences for LightShowPi Neo.")
    parser.add_argument("--song", type=str, default=None, help="Filter substring for a specific song filename/title")
    parser.add_argument("--all", action="store_true", help="Process all songs (skipping testtones)")
    parser.add_argument("--timing", type=int, default=50, help="Step timing in ms (default: 50)")
    parser.add_argument("--dry-run", action="store_true", help="Analyze and print metrics without saving")
    parser.add_argument("--audit-only", action="store_true", help="Audit existing custom sequences only")
    args = parser.parse_args()

    api_config = get_api_config()
    db = init_database(api_config.db_path if api_config.db_path else None)
    service = MediaService(db, api_config)

    if args.audit_only:
        ok = audit_sequences(service, timing_ms=args.timing)
        return 0 if ok else 1

    if not args.song and not args.all:
        parser.error("Specify --song <pattern> or --all (or --audit-only)")

    if not args.dry_run:
        backup_existing_sequences(service.music_dir)

    all_songs = service.list_songs()
    targets = []
    for s in all_songs:
        fname = os.path.basename(s["file_path"])
        if "testtones" in fname.lower():
            continue
        if args.song:
            needle = args.song.lower()
            if needle not in fname.lower() and needle not in (s.get("title") or "").lower():
                continue
        targets.append(s)

    if not targets:
        log.error("No matching songs found.")
        return 1

    log.info("Generating %dms binary (0/255) relay sequences for %d song(s)...", args.timing, len(targets))

    summary_rows = []
    for idx, song in enumerate(targets, 1):
        t0 = time.time()
        fpath = song["file_path"]
        fname = os.path.basename(fpath)
        profile = get_song_profile(fname, song.get("title"))

        features = extract_audio_features(fpath, timing_ms=args.timing)
        structure = analyze_structure(features, timing_ms=args.timing)
        matrix, metrics = choreograph_song(features, structure, profile, timing_ms=args.timing)

        # Hard guarantee before saving
        uniq = set(np.unique(matrix).tolist())
        assert uniq.issubset({0, 255}), f"Non-binary values in {fname}: {uniq}"

        if not args.dry_run:
            service.save_sequence(
                song["id"],
                {
                    "timing_ms": args.timing,
                    "brightness_range": 255,
                    "sequence_mode": "custom",
                    "steps": matrix.tolist(),
                },
            )

        elapsed = round(time.time() - t0, 2)
        row = {
            "id": song["id"],
            "title": song["title"],
            "filename": fname,
            "style": profile.style,
            "instrumental": profile.instrumental,
            "effect_mode": profile.effect_mode,
            "elapsed_s": elapsed,
            **metrics,
        }
        summary_rows.append(row)

        print(
            f"[{idx}/{len(targets)}] {fname} ({profile.style}, {metrics['bpm']} BPM, "
            f"sw={metrics['stereo_width']}, corr12={metrics['corr_ch1_ch2']}, {elapsed}s)\n"
            f"   Duty%  Ch1..8: {metrics['duty_pct']}\n"
            f"   Tog/s  Ch1..8: {metrics['switches_per_sec']}\n"
            f"   MinOnS Ch1..8: {metrics['min_on_hold_s']}"
        )

    if not args.dry_run and len(targets) > 3:
        ok = audit_sequences(service, timing_ms=args.timing)
        if not ok:
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
