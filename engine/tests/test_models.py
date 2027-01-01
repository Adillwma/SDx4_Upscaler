import hashlib
import threading
from dataclasses import replace
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from sdx4 import models
from sdx4.errors import Cancelled, EngineError


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@pytest.fixture
def served(tmp_path, monkeypatch):
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    folder = tmp_path / "web"
    folder.mkdir()
    data = bytes(range(256)) * 20_000
    (folder / "model.pth").write_bytes(data)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=folder))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield replace(
        models.get_model("realesrgan-x4plus"),
        url=f"http://127.0.0.1:{server.server_port}/model.pth",
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )
    server.shutdown()


def leftovers():
    return list(models.models_dir().iterdir())


def test_download_reports_progress_and_installs(served):
    seen = []
    models.download(served, lambda done, total: seen.append((done, total)))
    assert served.installed and seen[-1] == (served.size, served.size)
    models.remove(served)
    assert not served.installed


def test_corrupt_download_is_not_installed(served):
    with pytest.raises(EngineError, match="corrupted"):
        models.download(replace(served, sha256="0" * 64))
    assert leftovers() == []


def test_failed_download_can_be_retried(served):
    with pytest.raises(EngineError, match="internet connection"):
        models.download(replace(served, url=served.url.replace("model", "missing")))
    assert not served.installed and leftovers() == []
    models.download(served)
    assert served.installed


def test_cancelled_download_leaves_nothing(served):
    stop = threading.Event()
    with pytest.raises(Cancelled):
        models.download(served, lambda *_: stop.set(), stop)
    assert leftovers() == []


def test_interrupted_repository_download_is_not_installed():
    spec = models.get_model("sdx4")
    (spec.path / "blobs").mkdir(parents=True)
    assert not spec.installed
