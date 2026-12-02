"""Read technical and descriptive metadata from sound-effects files.

Neither soundfile nor mutagen exposes the Broadcast Wave ``bext`` chunk or
iXML, and those are where commercial SFX libraries (BOOM included) put their
descriptions, UCS categories and Soundminer fields. This module walks the
container chunks directly and never reads audio data: a file costs a few
small seeks and reads regardless of its length, which matters on a 5 TB
library sitting on NFS.

Supported:
  * RIFF / RF64 / BW64 WAVE: fmt, ds64, fact, data (size only), bext, iXML,
    LIST/INFO
  * AIFF / AIFC: COMM, NAME, AUTH, ANNO, (c), COMT is ignored
  * FLAC: STREAMINFO, VORBIS_COMMENT
  * anything else libsndfile reads (mp3, ogg): technical fields only

Everything returned is plain data; interpretation (which field is "the"
description, UCS resolution) lives in ``fields.py`` / ``ucs.py``.
"""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

# Chunks we read into memory. Anything larger than this is skipped rather
# than read; a multi-megabyte iXML is malformed, not metadata.
MAX_META_CHUNK = 4 * 1024 * 1024

_RF64_SIZE_SENTINEL = 0xFFFFFFFF

WAVE_FORMAT_PCM = 0x0001
WAVE_FORMAT_IEEE_FLOAT = 0x0003
WAVE_FORMAT_EXTENSIBLE = 0xFFFE

_INFO_NAMES = {
    "INAM": "title",
    "ICMT": "comment",
    "IKEY": "keywords",
    "IART": "artist",
    "ICOP": "copyright",
    "IPRD": "product",
    "IGNR": "genre",
    "ISBJ": "subject",
    "ICRD": "date",
    "ISFT": "software",
    "IENG": "engineer",
    "ISRC": "source",
}


class MetadataError(Exception):
    pass


@dataclass
class AudioMeta:
    container: str = ""          # wav | rf64 | aiff | aifc | flac | other
    codec: str = ""              # pcm | float | <aifc compression> | other
    sr: int = 0
    channels: int = 0
    bits: int = 0
    frames: int = 0
    # bext
    description: str = ""
    originator: str = ""
    originator_ref: str = ""
    origination_date: str = ""
    time_reference: int = 0
    coding_history: str = ""
    # iXML, flattened to "SECTION.FIELD" -> text (e.g. "USER.CATEGORY")
    ixml: dict[str, str] = field(default_factory=dict)
    # LIST/INFO, AIFF text chunks and FLAC vorbis comments, lower-cased keys
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return self.frames / self.sr if self.sr else 0.0

    def to_dict(self) -> dict[str, Any]:
        d = dict(self.__dict__)
        d["duration"] = self.duration
        return d


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _text(raw: bytes) -> str:
    raw = raw.split(b"\x00", 1)[0]
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        s = raw.decode("latin-1")
    return s.strip()


def _read_exact(f: BinaryIO, n: int) -> bytes:
    b = f.read(n)
    if len(b) != n:
        raise MetadataError("unexpected end of file")
    return b


def _extended_to_float(b: bytes) -> float:
    """80-bit IEEE 754 extended (AIFF sample rate) to float."""
    exp = ((b[0] & 0x7F) << 8) | b[1]
    mant = int.from_bytes(b[2:10], "big")
    if exp == 0 and mant == 0:
        return 0.0
    val = mant * 2.0 ** (exp - 16383 - 63)
    return -val if b[0] & 0x80 else val


# ---------------------------------------------------------------------------
# iXML
# ---------------------------------------------------------------------------

def _parse_kv_lines(text: str) -> dict[str, str]:
    """Some writers store USER as a text blob: 'KEY: value' or 'KEY=value' lines."""
    out: dict[str, str] = {}
    for line in text.replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line:
            continue
        for sep in ("=", ":"):
            if sep in line:
                k, v = line.split(sep, 1)
                k = k.strip().upper()
                if k and " " not in k:
                    out[k] = v.strip()
                break
    return out


def parse_ixml(xml_text: str) -> dict[str, str]:
    """Flatten an iXML document to {"SECTION.FIELD": text}.

    Top-level leaf elements become "PROJECT", "NOTE", ... . Sections with
    children (USER, ASWG, BEXT, ...) become "USER.CATEGORY" etc. A USER
    section holding a text blob is split into key/value lines. Repeated tags
    keep the first value.
    """
    xml_text = xml_text.strip().strip("\x00")
    if not xml_text:
        return {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return {}
    out: dict[str, str] = {}
    for child in root:
        tag = child.tag.upper()
        kids = list(child)
        if kids:
            for k in kids:
                if list(k):
                    continue  # deeper nesting (track lists, history) isn't descriptive
                key = f"{tag}.{k.tag.upper()}"
                val = (k.text or "").strip()
                if val and key not in out:
                    out[key] = val
        else:
            val = (child.text or "").strip()
            if not val:
                continue
            if tag == "USER" and ("\n" in val or "=" in val or ":" in val):
                for k, v in _parse_kv_lines(val).items():
                    out.setdefault(f"USER.{k}", v)
            else:
                out.setdefault(tag, val)
    return out


# ---------------------------------------------------------------------------
# WAVE (RIFF / RF64 / BW64)
# ---------------------------------------------------------------------------

def _parse_bext(meta: AudioMeta, data: bytes) -> None:
    if len(data) < 602 - 180 - 10:  # tolerate pre-v1 bext without loudness/reserved
        return
    meta.description = _text(data[0:256])
    meta.originator = _text(data[256:288])
    meta.originator_ref = _text(data[288:320])
    date = _text(data[320:330])
    time = _text(data[330:338])
    meta.origination_date = f"{date} {time}".strip()
    lo, hi = struct.unpack_from("<II", data, 338)
    meta.time_reference = (hi << 32) | lo
    if len(data) > 602:
        meta.coding_history = _text(data[602:])


def _parse_fmt(meta: AudioMeta, data: bytes) -> int:
    """Returns block_align."""
    if len(data) < 16:
        raise MetadataError("short fmt chunk")
    fmt_tag, ch, sr, _byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", data, 0)
    if fmt_tag == WAVE_FORMAT_EXTENSIBLE and len(data) >= 40:
        valid_bits = struct.unpack_from("<H", data, 18)[0]
        fmt_tag = struct.unpack_from("<H", data, 24)[0]  # first 2 bytes of SubFormat GUID
        if valid_bits:
            bits = valid_bits
    meta.channels = ch
    meta.sr = sr
    meta.bits = bits
    meta.codec = {WAVE_FORMAT_PCM: "pcm", WAVE_FORMAT_IEEE_FLOAT: "float"}.get(
        fmt_tag, f"0x{fmt_tag:04x}"
    )
    return block_align


def _parse_list_info(meta: AudioMeta, data: bytes) -> None:
    if data[:4] != b"INFO":
        return
    pos = 4
    while pos + 8 <= len(data):
        cid = data[pos:pos + 4].decode("latin-1")
        size = struct.unpack_from("<I", data, pos + 4)[0]
        val = _text(data[pos + 8:pos + 8 + size])
        name = _INFO_NAMES.get(cid, cid.lower())
        if val:
            meta.tags.setdefault(name, val)
        pos += 8 + size + (size & 1)


def _read_wave(f: BinaryIO, meta: AudioMeta, magic: bytes, file_size: int) -> None:
    meta.container = "wav" if magic == b"RIFF" else "rf64"
    _riff_size = struct.unpack("<I", _read_exact(f, 4))[0]
    if _read_exact(f, 4) != b"WAVE":
        raise MetadataError("RIFF file is not WAVE")

    ds64_data_size: int | None = None
    ds64_table: dict[str, int] = {}
    block_align = 0
    data_size: int | None = None
    fact_frames: int | None = None

    while True:
        hdr = f.read(8)
        if len(hdr) < 8:
            break
        cid = hdr[:4]
        size = struct.unpack("<I", hdr[4:])[0]
        if size == _RF64_SIZE_SENTINEL:
            if cid == b"data" and ds64_data_size is not None:
                size = ds64_data_size
            else:
                size = ds64_table.get(cid.decode("latin-1"), size)
        start = f.tell()

        if cid == b"ds64":
            d = _read_exact(f, min(size, MAX_META_CHUNK))
            _riff64, ds64_data_size, _samples = struct.unpack_from("<QQQ", d, 0)
            if len(d) >= 28:
                n = struct.unpack_from("<I", d, 24)[0]
                for i in range(n):
                    o = 28 + i * 12
                    if o + 12 > len(d):
                        break
                    tid = d[o:o + 4].decode("latin-1")
                    ds64_table[tid] = struct.unpack_from("<Q", d, o + 4)[0]
        elif cid == b"fmt ":
            block_align = _parse_fmt(meta, _read_exact(f, min(size, MAX_META_CHUNK)))
        elif cid == b"fact" and size >= 4:
            fact_frames = struct.unpack("<I", _read_exact(f, 4))[0]
        elif cid == b"data":
            data_size = size
            # Data chunk at the end with a bogus size (streamed writers): clamp.
            if start + size > file_size:
                data_size = max(0, file_size - start)
        elif cid == b"bext" and size <= MAX_META_CHUNK:
            _parse_bext(meta, _read_exact(f, size))
        elif cid in (b"iXML", b"ixml") and size <= MAX_META_CHUNK:
            meta.ixml = parse_ixml(_text_xml(_read_exact(f, size)))
        elif cid == b"LIST" and size <= MAX_META_CHUNK:
            _parse_list_info(meta, _read_exact(f, size))

        nxt = start + size + (size & 1)
        if nxt >= file_size:
            break
        f.seek(nxt)

    if data_size is not None and block_align:
        meta.frames = data_size // block_align
    elif fact_frames is not None:
        meta.frames = fact_frames


def _text_xml(raw: bytes) -> str:
    raw = raw.rstrip(b"\x00")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


# ---------------------------------------------------------------------------
# AIFF / AIFC
# ---------------------------------------------------------------------------

_AIFF_TEXT = {b"NAME": "title", b"AUTH": "artist", b"(c) ": "copyright", b"ANNO": "comment"}


def _read_aiff(f: BinaryIO, meta: AudioMeta, file_size: int) -> None:
    _size = struct.unpack(">I", _read_exact(f, 4))[0]
    form = _read_exact(f, 4)
    if form not in (b"AIFF", b"AIFC"):
        raise MetadataError("FORM file is not AIFF")
    meta.container = form.decode().lower()
    meta.codec = "pcm"
    while True:
        hdr = f.read(8)
        if len(hdr) < 8:
            break
        cid = hdr[:4]
        size = struct.unpack(">I", hdr[4:])[0]
        start = f.tell()
        if cid == b"COMM":
            d = _read_exact(f, min(size, 256))
            ch, frames, bits = struct.unpack_from(">hIh", d, 0)
            meta.channels, meta.frames, meta.bits = ch, frames, bits
            meta.sr = int(round(_extended_to_float(d[8:18])))
            if form == b"AIFC" and len(d) >= 22:
                comp = d[18:22].decode("latin-1").strip()
                meta.codec = {"NONE": "pcm", "sowt": "pcm", "fl32": "float",
                              "FL32": "float", "fl64": "float"}.get(comp, comp)
        elif cid in _AIFF_TEXT and size <= MAX_META_CHUNK:
            val = _text(_read_exact(f, size))
            if val:
                meta.tags.setdefault(_AIFF_TEXT[cid], val)
        elif cid in (b"iXML", b"ixml") and size <= MAX_META_CHUNK:
            meta.ixml = parse_ixml(_text_xml(_read_exact(f, size)))
        nxt = start + size + (size & 1)
        if nxt >= file_size:
            break
        f.seek(nxt)


# ---------------------------------------------------------------------------
# FLAC
# ---------------------------------------------------------------------------

def _read_flac(f: BinaryIO, meta: AudioMeta) -> None:
    meta.container = "flac"
    meta.codec = "flac"
    while True:
        hdr = f.read(4)
        if len(hdr) < 4:
            break
        last = hdr[0] & 0x80
        btype = hdr[0] & 0x7F
        size = int.from_bytes(hdr[1:4], "big")
        if btype == 0:  # STREAMINFO
            d = _read_exact(f, size)
            v = int.from_bytes(d[10:18], "big")
            meta.sr = v >> 44
            meta.channels = ((v >> 41) & 0x7) + 1
            meta.bits = ((v >> 36) & 0x1F) + 1
            meta.frames = v & 0xFFFFFFFFF
        elif btype == 4 and size <= MAX_META_CHUNK:  # VORBIS_COMMENT
            d = _read_exact(f, size)
            vlen = struct.unpack_from("<I", d, 0)[0]
            pos = 4 + vlen
            n = struct.unpack_from("<I", d, pos)[0]
            pos += 4
            for _ in range(n):
                if pos + 4 > len(d):
                    break
                ln = struct.unpack_from("<I", d, pos)[0]
                s = d[pos + 4:pos + 4 + ln].decode("utf-8", "replace")
                pos += 4 + ln
                if "=" in s:
                    k, v = s.split("=", 1)
                    if v.strip():
                        meta.tags.setdefault(k.strip().lower(), v.strip())
        else:
            f.seek(size, 1)
        if last:
            break


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def read_metadata(path: str | Path) -> AudioMeta:
    """Parse a file's container metadata. Raises MetadataError on unreadable files."""
    path = Path(path)
    meta = AudioMeta()
    file_size = path.stat().st_size
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic in (b"RIFF", b"RF64", b"BW64"):
            _read_wave(f, meta, magic, file_size)
        elif magic == b"FORM":
            _read_aiff(f, meta, file_size)
        elif magic == b"fLaC":
            _read_flac(f, meta)
        else:
            _read_with_soundfile(path, meta)
    if not meta.sr:
        raise MetadataError("no sample rate found")
    return meta


def _read_with_soundfile(path: Path, meta: AudioMeta) -> None:
    try:
        import soundfile as sf
        info = sf.info(str(path))
    except Exception as e:
        raise MetadataError(f"unsupported file: {e}") from e
    meta.container = (info.format or "other").lower()
    meta.codec = (info.subtype or "").lower()
    meta.sr = int(info.samplerate)
    meta.channels = int(info.channels)
    meta.frames = int(info.frames)
