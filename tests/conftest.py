"""Fixtures: tiny audio files with real BWF/iXML metadata, written by hand.

No GPU and no network: tests that need embeddings use ``FakeEmbedder``.
"""

from __future__ import annotations

import os
import struct
import tempfile
from pathlib import Path

# Before anything imports dammit: dammit.paths resolves its folders at import.
# Every root goes to a throwaway dir, so no test reads the live config or index
# (a dev checkout's dammit/config is the real dammitData) or writes cuss.toml.
_ISO = Path(tempfile.mkdtemp(prefix="dammit-tests-"))
for _var, _sub in (("CUSS_CONFIG_DIR", "cuss-config"), ("CUSS_DATA_DIR", "cuss-data"),
                   ("DAMMIT_CONFIG_DIR", "config"), ("DAMMIT_DATA_DIR", "data")):
    os.environ[_var] = str(_ISO / _sub)

import numpy as np
import pytest

from dammit.core.config import BUILTIN_DEFAULTS, _deep_merge
from dammit.core.index.catalog import Catalog
from dammit.core.index.ucs import get_table

SR = 48000


def pcm16(seconds: float = 0.5, freq: float = 440.0, channels: int = 1,
          sr: int = SR, amp: float = 0.5) -> bytes:
    t = np.arange(int(seconds * sr)) / sr
    x = (amp * np.sin(2 * np.pi * freq * t) * 32767).astype("<i2")
    if channels > 1:
        x = np.repeat(x[:, None], channels, axis=1)
    return x.tobytes()


def bext_chunk(description: str, originator: str = "TestCo", coding_history: str = "") -> bytes:
    d = bytearray(602)
    d[0:256] = description.encode()[:256].ljust(256, b"\0")
    d[256:288] = originator.encode().ljust(32, b"\0")
    d[288:320] = b"REF123".ljust(32, b"\0")
    d[320:330] = b"2024-05-01"
    d[330:338] = b"12:34:56"
    struct.pack_into("<II", d, 338, 96000, 0)
    struct.pack_into("<H", d, 346, 2)
    return bytes(d) + coding_history.encode()


def ixml_chunk(user: dict[str, str] | None = None, user_blob: str | None = None,
               extra: str = "") -> bytes:
    parts = ["<?xml version=\"1.0\" encoding=\"UTF-8\"?><BWFXML><IXML_VERSION>2.10</IXML_VERSION>"]
    parts.append("<PROJECT>Test Project</PROJECT>")
    if user:
        parts.append("<USER>" + "".join(f"<{k}>{v}</{k}>" for k, v in user.items()) + "</USER>")
    if user_blob is not None:
        parts.append(f"<USER>{user_blob}</USER>")
    parts.append(extra)
    parts.append("</BWFXML>")
    return "".join(parts).encode()


def _chunk(cid: bytes, data: bytes) -> bytes:
    pad = b"\0" if len(data) & 1 else b""
    return cid + struct.pack("<I", len(data)) + data + pad


def write_wav(path: Path, *, seconds: float = 0.5, channels: int = 1, sr: int = SR,
              freq: float = 440.0, bext: bytes | None = None, ixml: bytes | None = None,
              info: dict[str, str] | None = None, data_first: bool = False) -> Path:
    audio = pcm16(seconds, freq, channels, sr)
    fmt = struct.pack("<HHIIHH", 1, channels, sr, sr * channels * 2, channels * 2, 16)
    chunks = [_chunk(b"fmt ", fmt)]
    meta = []
    if bext is not None:
        meta.append(_chunk(b"bext", bext))
    if ixml is not None:
        meta.append(_chunk(b"iXML", ixml))
    if info:
        sub = b"".join(_chunk(k.encode(), v.encode() + b"\0") for k, v in info.items())
        meta.append(_chunk(b"LIST", b"INFO" + sub))
    data = _chunk(b"data", audio)
    # Writers differ on chunk order; metadata after data must still be found.
    chunks += [data] + meta if data_first else meta + [data]
    body = b"WAVE" + b"".join(chunks)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def write_rf64(path: Path, *, seconds: float = 0.5, channels: int = 2, sr: int = SR,
               bext: bytes | None = None) -> Path:
    audio = pcm16(seconds, 220.0, channels, sr)
    frames = len(audio) // (channels * 2)
    fmt = struct.pack("<HHIIHH", 1, channels, sr, sr * channels * 2, channels * 2, 16)
    ds64 = struct.pack("<QQQI", 0, len(audio), frames, 0)
    chunks = [_chunk(b"ds64", ds64), _chunk(b"fmt ", fmt)]
    if bext is not None:
        chunks.append(_chunk(b"bext", bext))
    chunks.append(b"data" + struct.pack("<I", 0xFFFFFFFF) + audio)
    body = b"WAVE" + b"".join(chunks)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RF64" + struct.pack("<I", 0xFFFFFFFF) + body)
    return path


def write_sf(path: Path, fmt: str, *, seconds: float = 0.5, channels: int = 1,
             sr: int = 44100, subtype: str = "PCM_24") -> Path:
    import soundfile as sf

    t = np.arange(int(seconds * sr)) / sr
    x = 0.3 * np.sin(2 * np.pi * 330 * t)
    if channels > 1:
        x = np.repeat(x[:, None], channels, axis=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), x, sr, format=fmt, subtype=subtype)
    return path


@pytest.fixture
def ucs():
    return get_table()


@pytest.fixture(autouse=True)
def _no_real_ollama(monkeypatch):
    """Never reach a real Ollama: the env var wins over any config, including
    the defaults.json a server-level test writes. Port 9 (discard) refuses fast."""
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")


@pytest.fixture
def cfg(tmp_path):
    return _deep_merge(BUILTIN_DEFAULTS, {
        "index_dir": str(tmp_path / "index"),
        "index": {"scan_workers": 2},
        "embed": {"decode_workers": 0, "batch_windows": 4, "shard_files": 3,
                  "window_s": 1.0, "hop_s": 0.5, "max_windows": 4},
    })


@pytest.fixture
def catalog(tmp_path, ucs):
    c = Catalog(tmp_path / "index" / "catalog.sqlite", ucs=ucs)
    yield c
    c.close()


@pytest.fixture
def library(tmp_path):
    """A small fake library: UCS-named BOOM-style files plus a non-UCS one."""
    root = tmp_path / "BOOM"
    write_wav(root / "Doors" / "DOORWood_Heavy Oak Slam Close_B00M_DOORS.wav",
              bext=bext_chunk("Heavy oak door slam, close perspective, big wooden thud"),
              ixml=ixml_chunk({"LIBRARY": "Doors", "MANUFACTURER": "BOOM Library",
                               "KEYWORDS": "door, slam, wood, oak"}))
    write_wav(root / "Doors" / "DOORMetl_Steel Hatch Clang_B00M_DOORS.wav", freq=1200.0,
              bext=bext_chunk("Steel hatch slammed shut, metallic clang"))
    write_wav(root / "Guns" / "GUNPis_9mm Single Shot Outdoor_B00M_GUNS.wav", freq=90.0,
              channels=2, bext=bext_chunk("9mm pistol single shot, outdoor tail"),
              data_first=True)
    write_wav(root / "Misc" / "rain_on_tin_roof_01.wav", seconds=1.5, freq=3000.0,
              ixml=ixml_chunk({"CATEGORY": "RAIN", "SUBCATEGORY": "GENERAL",
                               "DESCRIPTION": "Rain hitting a tin roof, steady"}))
    # Junk the scanner must skip
    (root / "Doors" / "._DOORWood_Heavy Oak Slam Close_B00M_DOORS.wav").write_bytes(b"\0" * 64)
    (root / "Doors" / "readme.txt").write_text("not audio")
    return root


class FakeEmbedder:
    """Deterministic stand-in for ClapEmbedder. A window's vector is derived from
    its dominant frequency, so similar tones get similar vectors."""

    model_id = "fake/clap"
    dim = 8

    def __init__(self):
        self.preparer = _FakePreparer()

    def load(self):
        pass

    def embed_features(self, feats):
        f = feats["input_features"]  # [n, 1] dominant frequency
        return np.stack([_freq_vec(v[0]) for v in f]).astype(np.float32)

    def embed_text(self, texts):
        # Numeric text is a frequency; anything else maps to an arbitrary tone.
        def f(t):
            try:
                return float(t)
            except ValueError:
                return 100.0 + sum(map(ord, t)) % 5000
        return np.stack([_freq_vec(f(t)) for t in texts]).astype(np.float32)

    def embed_audio(self, windows):
        return self.embed_features(self.preparer(windows))


class _FakePreparer:
    def __call__(self, windows):
        out = []
        for w in windows:
            spec = np.abs(np.fft.rfft(w))
            freq = np.argmax(spec) * 48000 / len(w)
            out.append([freq])
        return {"input_features": np.asarray(out, dtype=np.float32)}


def _freq_vec(freq: float) -> np.ndarray:
    # Log-frequency position on a ring: nearby frequencies -> nearby vectors.
    pos = np.log2(max(freq, 20.0) / 20.0)
    v = np.array([np.cos(pos * k * 0.7) for k in range(1, 9)]) + 0.01
    return v / np.linalg.norm(v)


@pytest.fixture
def fake_embedder():
    return FakeEmbedder()
