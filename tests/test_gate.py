"""POST /unload: the GPU freed at once when idle, else when the job ends."""

from __future__ import annotations

import threading
import time

from dammit.core.engines.diffsynth_backend import DiffSynthBackend
from dammit.core.gate import Gate
from tests.test_server import client  # noqa: F401 - a fixture


def test_unload_waits_for_the_last_user():
    freed = []
    gate = Gate(lambda: freed.append(1))
    with gate.use():
        with gate.use():
            assert not gate.unload(0)
        assert not freed
    assert freed == [1]
    with gate.use():
        pass
    assert freed == [1]
    assert gate.unload(0) and freed == [1, 1]


class Pipe:
    def __init__(self, managed):
        self.vram_management_enabled = managed
        self.demoted = 0

    def load_models_to_device(self, names):
        assert names == []
        self.demoted += 1


def test_offloaded_pipelines_stay_in_ram_and_whole_ones_go():
    b = DiffSynthBackend({}, {}, log=lambda *_: None)
    ltx, ace = Pipe(True), Pipe(False)
    b.pipelines = {"ltx:low": ltx, "ace:none": ace}
    assert b.on_gpu() == ["ace:none"]
    b.free_gpu()
    assert list(b.pipelines) == ["ltx:low"] and ltx.demoted == 1 and b.on_gpu() == []


def test_unload_route(client):  # noqa: F811
    import torch  # noqa: F401 - _free_gpu does nothing until something imported it

    sep = client.server.matcher.separator
    sep._model = object()
    assert client.get("/health").json()["loaded"] == ["demucs"]
    assert client.post("/unload").json() == {"done": True, "loaded": []}
    assert client.get("/health").json()["app"] == "dammit"

    # A GPU job keeps its models until it ends; then they go without asking again.
    hold, started = threading.Event(), threading.Event()

    def work(_ctx):
        sep._model = object()
        started.set()
        assert hold.wait(10)

    async def start():
        return client.server.jobs.start("test", work, gpu=True)

    client.portal.call(start)
    assert started.wait(5)
    assert client.post("/unload", json={"wait": 0.05}).json() == {
        "done": False, "loaded": ["demucs"]}
    hold.set()
    until = time.monotonic() + 5
    while sep.loaded and time.monotonic() < until:
        time.sleep(0.02)
    assert not sep.loaded
