"""Put new audio back onto a video: the video stream is copied, never re-encoded.

PyAV remuxes the source's video packets untouched and encodes the new track:
- ``aac`` (256 kb/s) in .mp4, the deliverable;
- ``pcm`` (16-bit) in .mov, for an editor that wants the mix lossless.

The audio is trimmed or padded to the video's duration, so a mix that runs a
few ms long, like LTX's 5.01 s for a 121-frame clip, never extends the file
with black frames.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import numpy as np


def video_duration(path: Path | str) -> float | None:
    import av

    with av.open(str(path)) as c:
        if not c.streams.video:
            return None
        v = c.streams.video[0]
        if v.duration is not None and v.time_base:
            return float(v.duration * v.time_base)
        if c.duration:
            return c.duration / 1_000_000
    return None


def has_video(path: Path | str) -> bool:
    try:
        import av

        with av.open(str(path)) as c:
            return bool(c.streams.video)
    except Exception:  # noqa: BLE001
        return False


def mux_audio(video_path: Path | str, audio: np.ndarray, sr: int, out_path: Path | str,
              codec: str = "aac", bitrate: int = 256_000) -> dict:
    """Write ``out_path``: the video stream of ``video_path`` plus ``audio`` [C, T] float."""
    import av

    out_path = Path(out_path)
    dur = video_duration(video_path)
    x = np.asarray(audio, dtype=np.float32)
    if x.shape[0] == 1:
        x = np.repeat(x, 2, axis=0)
    x = np.clip(x[:2], -1.0, 1.0)
    if dur:
        n = int(round(dur * sr))
        if x.shape[1] < n:
            x = np.concatenate([x, np.zeros((2, n - x.shape[1]), np.float32)], axis=1)
        x = x[:, :n]

    with av.open(str(video_path)) as inp:
        vin = inp.streams.video[0]
        with av.open(str(out_path), "w") as out:
            vout = out.add_stream_from_template(vin)
            if codec == "aac":
                aout = out.add_stream("aac", rate=sr, layout="stereo")
                aout.bit_rate = bitrate
                fmt = "fltp"
            elif codec == "pcm":
                aout = out.add_stream("pcm_s16le", rate=sr, layout="stereo")
                fmt = "s16"
            else:
                raise ValueError(f"unknown audio codec '{codec}'")
            aout.time_base = Fraction(1, sr)

            for pkt in inp.demux(vin):
                if pkt.dts is None:
                    continue
                pkt.stream = vout
                out.mux(pkt)

            frame_size = aout.codec_context.frame_size or 1024
            for i in range(0, x.shape[1], frame_size):
                chunk = x[:, i:i + frame_size]
                if fmt == "s16":
                    arr = (chunk.T * 32767.0).astype(np.int16).reshape(1, -1)   # packed
                else:
                    arr = np.ascontiguousarray(chunk)                           # planar
                frame = av.AudioFrame.from_ndarray(arr, format=fmt, layout="stereo")
                frame.sample_rate = sr
                frame.pts = i
                frame.time_base = Fraction(1, sr)
                for p in aout.encode(frame):
                    out.mux(p)
            for p in aout.encode(None):
                out.mux(p)
    return {"path": str(out_path), "codec": codec, "video_duration": dur,
            "audio_duration": round(x.shape[1] / sr, 4)}
