"""Match sessions on disk: one directory each.

    <matches_dir>/<id>/session.json   source, detection params, events (+ candidates, decisions), renders
    <matches_dir>/<id>/source.wav     48 kHz float, the scratch track as analysed
    <matches_dir>/<id>/dialogue.wav   separated stems (effects.wav = source when not separated)
    <matches_dir>/<id>/effects.wav
    <matches_dir>/<id>/render-N-mix.wav / render-N-fx.wav

Ids share the generation id format and regex. Audio names are matched
against AUDIO_RE before any path is built.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from dammit.core.engines.generations import GEN_ID_RE, GenerationStore
from dammit.paths import DATA_DIR

AUDIO_RE = re.compile(r"^(source|dialogue|effects|render-\d{1,4}-(mix|fx|orig|bed|gen))$")


def resolve_matches_dir(cfg: dict[str, Any]) -> Path:
    d = cfg.get("match", {}).get("sessions_dir") or ""
    return Path(d).expanduser() if d else DATA_DIR / "matches"


class SessionStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def lock(self, sid: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(sid, threading.Lock())

    def new_id(self) -> str:
        return GenerationStore(self.root).new_id()

    def dir_of(self, sid: str) -> Path:
        if not GEN_ID_RE.match(sid or ""):
            raise KeyError(sid)
        return self.root / sid

    def audio_path(self, sid: str, name: str) -> Path:
        if not AUDIO_RE.match(name or ""):
            raise KeyError(name)
        p = self.dir_of(sid) / f"{name}.wav"
        if not p.exists():
            raise KeyError(name)
        return p

    def write_audio(self, sid: str, name: str, audio: np.ndarray, sr: int) -> None:
        import soundfile as sf

        if not AUDIO_RE.match(name):
            raise KeyError(name)
        d = self.dir_of(sid)
        d.mkdir(parents=True, exist_ok=True)
        sf.write(str(d / f"{name}.wav"), np.ascontiguousarray(audio.T, dtype=np.float32), sr,
                 subtype="FLOAT")

    def read_audio(self, sid: str, name: str) -> tuple[np.ndarray, int]:
        import soundfile as sf

        data, sr = sf.read(str(self.audio_path(sid, name)), dtype="float32", always_2d=True)
        return np.ascontiguousarray(data.T), sr

    def save(self, session: dict[str, Any]) -> dict[str, Any]:
        d = self.dir_of(session["id"])
        d.mkdir(parents=True, exist_ok=True)
        session["updated_at"] = time.time()
        tmp = d / "session.json.tmp"
        tmp.write_text(json.dumps(session, indent=1, default=str))
        tmp.replace(d / "session.json")
        return session

    def get(self, sid: str) -> dict[str, Any]:
        p = self.dir_of(sid) / "session.json"
        if not p.exists():
            raise KeyError(sid)
        return json.loads(p.read_text(encoding="utf-8"))

    def list(self, limit: int = 200) -> list[dict[str, Any]]:
        if not self.root.exists():
            return []
        out = []
        for d in sorted(self.root.iterdir(), reverse=True):
            if not GEN_ID_RE.match(d.name) or not (d / "session.json").exists():
                continue
            try:
                s = json.loads((d / "session.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            evs = s.get("events", [])
            out.append({
                "id": s["id"], "name": s.get("source", {}).get("name"), "created_at": s.get("created_at"),
                "duration": s.get("duration"), "events": len(evs),
                "decided": sum(1 for e in evs if (e.get("decision") or {}).get("mode") in ("swap", "generate")),
                "renders": len(s.get("renders", [])),
            })
            if len(out) >= limit:
                break
        return out

    def delete(self, sid: str) -> bool:
        d = self.dir_of(sid)
        if not d.exists():
            return False
        shutil.rmtree(d)
        return True
