"""Drives the engine the way the app does: a real process, JSON over stdio."""

import json
import queue
import subprocess
import sys
import threading

import numpy as np
import pytest
from PIL import Image


class Engine:
    def __init__(self):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "sdx4", "serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.messages: queue.Queue = queue.Queue()
        self.events: list[dict] = []
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            self.messages.put(json.loads(line))

    def call(self, method, params=None):
        self.next_id += 1
        request = {"id": self.next_id, "method": method, "params": params or {}}
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        while True:
            message = self.messages.get(timeout=60)
            if message.get("id") == self.next_id:
                return message
            self.events.append(message)

    def wait(self, *names):
        for i, event in enumerate(self.events):
            if event["event"] in names:
                return self.events.pop(i)["data"]
        while True:
            message = self.messages.get(timeout=60)
            if message["event"] in names:
                return message["data"]
            self.events.append(message)

    def close(self):
        self.process.stdin.close()
        return self.process.wait(timeout=30)


@pytest.fixture
def engine():
    engine = Engine()
    yield engine
    if engine.process.poll() is None:
        engine.process.kill()
        engine.process.wait()


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "pictures" / "phöto.png"
    path.parent.mkdir()
    pixels = np.random.default_rng(0).integers(0, 256, (200, 300, 3), np.uint8)
    Image.fromarray(pixels).save(path)
    return path


def job(tmp_path, *paths, **settings):
    return {
        "items": [{"id": str(i), "path": str(p)} for i, p in enumerate(paths)],
        "output_dir": str(tmp_path / "out"),
        "settings": {"model": "bicubic", "tile": 64, **settings},
    }


def test_batch_continues_after_a_bad_file(engine, tmp_path, photo):
    bad = tmp_path / "bad.png"
    bad.write_text("nope")
    assert "error" not in engine.call("job.start", job(tmp_path, bad, photo))
    assert "not an image" in engine.wait("item.failed")["error"]
    finished = engine.wait("item.finished")
    assert Image.open(finished["output"]).size == (1200, 800)
    assert engine.wait("job.finished") == {"done": 1, "failed": 1, "cancelled": False}
    tiles = [e["data"] for e in engine.events if e["event"] == "item.tile"]
    assert tiles and tiles[0]["image"].startswith("data:image/jpeg;base64,")
    assert max(t["x"] + t["width"] for t in tiles) == 300
    area = ("x", "y", "width", "height")
    working = [e["data"] for e in engine.events if e["event"] == "item.working"]
    assert [[w[k] for k in area] for w in working] == [[t[k] for k in area] for t in tiles]


def test_pause_resume_cancel(engine, tmp_path, photo):
    engine.call("job.start", job(tmp_path, *[photo] * 200))
    engine.wait("item.finished")
    engine.call("job.pause")
    with pytest.raises(queue.Empty):  # drain what was in flight, then expect silence
        while True:
            engine.messages.get(timeout=1)
    assert "still running" in engine.call("job.start", job(tmp_path, photo))["error"]
    engine.call("job.resume")
    engine.wait("item.finished")
    engine.call("job.cancel")
    assert engine.wait("job.finished")["cancelled"]
    assert not list((tmp_path / "out").glob("*.part"))
    assert "error" not in engine.call("job.start", job(tmp_path, photo))
    assert engine.wait("job.finished")["done"] == 1


def test_trying_an_area(engine, photo):
    area = {"path": str(photo), "x": 250, "y": 20, "width": 128, "height": 64}
    engine.call("job.test", {**area, "settings": {"model": "bicubic", "scale": 2}})
    result = engine.wait("test.finished")
    assert (result["x"], result["width"], result["height"]) == (250, 50, 64)


def test_scan_folder_and_view(engine, photo):
    (photo.parent / "notes.txt").write_text("skip me")
    (photo.parent / "broken.jpg").write_text("x")
    found = engine.call("files.scan", {"paths": [str(photo.parent)]})["result"]
    assert [i["name"] for i in found["images"]] == ["phöto.png"]
    assert [s["name"] for s in found["skipped"]] == ["broken.jpg"]
    opened = engine.call("image.open", {"path": str(photo)})["result"]
    assert (opened["width"], opened["height"]) == (300, 200)
    view = {"path": str(photo), "x": -5, "y": 10, "width": 50, "height": 50}
    reply = engine.call("image.view", {**view, "out_width": 200, "out_height": 200})
    assert reply["result"]["image"].startswith("data:image/")


def test_bad_requests_get_errors_not_crashes(engine, tmp_path, photo):
    engine.process.stdin.write("not json\n")
    assert "error" in engine.call("no.such.method")
    assert "steps" in engine.call("job.start", job(tmp_path, photo, steps=9999))["error"]
    assert engine.call("hello")["result"]["version"]


def test_settings_round_trip_and_recovery(engine, tmp_path):
    settings = engine.call("settings.get")["result"]
    assert settings["upscale"]["model"] == "sdx4"
    settings["theme"] = "dark"
    engine.call("settings.set", settings)
    assert engine.call("settings.get")["result"]["theme"] == "dark"
    (tmp_path / "config" / "settings.json").write_text("{broken")
    assert engine.call("settings.get")["result"]["theme"] == "system"
    assert "theme" in engine.call("settings.set", {"theme": "plaid"})["error"]


def test_engine_exits_when_the_app_goes_away(engine, tmp_path, photo):
    engine.call("job.start", job(tmp_path, *[photo] * 200))
    engine.wait("item.started")
    assert engine.close() == 0


def test_blend_can_be_changed_after_upscaling(engine, tmp_path, photo):
    engine.call("job.start", job(tmp_path, photo, blend=0.5))
    first = engine.wait("item.finished")
    engine.wait("job.finished")
    assert first["output"].endswith("phöto_x4_blend50.png")
    assert first["master"] != first["output"]

    request = job(tmp_path, photo, blend=0)
    request["items"][0]["master"] = first["master"]
    assert "error" not in engine.call("job.blend", request)
    full = engine.wait("item.blended")
    engine.wait("job.finished")
    # Going back to no blend gives exactly what upscaling without one gives.
    engine.call("job.start", job(tmp_path, photo))
    plain = engine.wait("item.finished")
    engine.wait("job.finished")
    assert plain["master"] == plain["output"]
    a, b = (np.asarray(Image.open(f["output"])) for f in (full, plain))
    np.testing.assert_array_equal(a, b)
    half = np.asarray(Image.open(first["output"])).astype(int)
    enlarged = np.asarray(Image.open(photo).resize((1200, 800), Image.Resampling.LANCZOS))
    assert np.abs(half - (a.astype(int) + enlarged) / 2).max() <= 1

    Image.new("RGB", (50, 70)).save(photo)
    engine.call("job.blend", request)
    assert "has changed" in engine.wait("item.blend_failed")["error"]
    engine.wait("job.finished")
    assert engine.close() == 0
    assert not list((tmp_path / "cache" / "masters").iterdir())
