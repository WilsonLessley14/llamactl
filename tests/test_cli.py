import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from llamactl import shell
from llamactl.cli import main
from llamactl.shell import Paths

MODEL = b"GGUF" + bytes(range(256)) * 40


@pytest.fixture
def paths(tmp_path):
    return Paths.for_home(tmp_path)


@pytest.fixture
def run(paths):
    return lambda *argv: main(list(argv), paths)


@pytest.fixture
def server():
    """Mimics Hugging Face: checksum headers, range requests, 404s."""

    class Handler(BaseHTTPRequestHandler):
        body, sha, ranges = MODEL, hashlib.sha256(MODEL).hexdigest(), []

        def do_HEAD(self):
            self.reply(send_body=False)

        def do_GET(self):
            self.ranges.append(self.headers.get("Range"))
            self.reply(send_body=True)

        def reply(self, send_body):
            if "missing" in self.path:
                self.send_error(404)
                return
            requested = self.headers.get("Range")
            start = int(requested.removeprefix("bytes=").rstrip("-")) if requested else 0
            self.send_response(206 if requested else 200)
            if requested:
                end = len(self.body) - 1
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(self.body)}")
            self.send_header("Content-Length", str(len(self.body) - start))
            self.send_header("X-Linked-Size", str(len(self.body)))
            self.send_header("X-Linked-ETag", f'"{self.sha}"')
            self.end_headers()
            if send_body:
                self.wfile.write(self.body[start:])

        def log_message(self, *_):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{httpd.server_port}"
    yield Handler
    httpd.shutdown()
    httpd.server_close()


def add_model(paths, name):
    paths.models.mkdir(parents=True, exist_ok=True)
    paths.model(name).write_bytes(MODEL)


def test_pull(run, paths, server):
    assert run("pull", f"{server.url}/M-Q8.gguf") == 0
    assert paths.model("M-Q8").read_bytes() == MODEL
    assert [p.name for p in paths.models.iterdir()] == ["M-Q8.gguf"]
    assert run("pull", f"{server.url}/M-Q8.gguf") == 1  # never overwrites


def test_pull_resumes(run, paths, server):
    paths.models.mkdir(parents=True)
    (paths.models / "M.gguf.part").write_bytes(MODEL[:1000])
    assert run("pull", f"{server.url}/M.gguf") == 0
    assert server.ranges == ["bytes=1000-"]
    assert paths.model("M").read_bytes() == MODEL


def test_pull_finished_part_is_not_fetched_again(run, paths, server):
    paths.models.mkdir(parents=True)
    (paths.models / "M.gguf.part").write_bytes(MODEL)
    assert run("pull", f"{server.url}/M.gguf") == 0
    assert server.ranges == []


def test_pull_http_error_saves_nothing(run, paths, server):
    assert run("pull", f"{server.url}/missing.gguf") == 1
    assert list(paths.models.iterdir()) == []


@pytest.mark.parametrize("change", [{"sha": "00" * 32}, {"body": b"<html>" + MODEL[6:]}])
def test_pull_rejects_bad_content(run, paths, server, change):
    for key, value in change.items():
        setattr(server, key, value)
    assert run("pull", f"{server.url}/M.gguf") == 1
    assert list(paths.models.iterdir()) == []


def test_profile_workflow(run, paths, capsys):
    assert run("new", "fast", "--from", "default") == 0
    assert run("new", "fast") == 1
    profile = paths.profile("fast")
    profile.write_text('model = "Other"\n[flags]\nctx-size = 32')

    assert run("use", "fast") == 1  # model not downloaded
    assert shell.active_name(paths) == "default"
    add_model(paths, "Other")
    assert run("use", "fast") == 0
    assert shell.active_name(paths) == "fast"

    capsys.readouterr()
    assert run("show") == 0
    assert "--ctx-size 32" in capsys.readouterr().out
    assert run("profiles") == 0
    out = capsys.readouterr().out
    assert "* fast  Other" in out and "  default  Qwen" in out


def test_user_default_overrides_shipped(run, paths):
    paths.profile("default").parent.mkdir(parents=True)
    paths.profile("default").write_text('model = "Mine"')
    assert shell.load_profile(paths, "default").model == "Mine"


def test_rm(run, paths, monkeypatch):
    active = shell.load_profile(paths, "default").model
    add_model(paths, active)
    add_model(paths, "Spare")
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert run("rm", "Spare") == 0 and paths.model("Spare").exists()
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert run("rm", "Spare") == 0 and not paths.model("Spare").exists()
    assert run("rm", active) == 1 and paths.model(active).exists()
    assert run("rm", "../x") == 1


def test_setup_harness_replaces_store_symlink(run, paths, tmp_path):
    store = tmp_path / "store.json"
    store.write_text('{"providers": {"other": {}}}')
    paths.pi_models.parent.mkdir(parents=True)
    paths.pi_models.symlink_to(store)
    assert run("setup-harness") == 0
    assert not paths.pi_models.is_symlink()
    providers = json.loads(paths.pi_models.read_text())["providers"]
    assert providers["llama-cpp"]["models"][0]["contextWindow"] == 128000
    assert "other" in providers
    assert store.read_text() == '{"providers": {"other": {}}}'


def fake_program(paths, name, script):
    program = paths.mlx_venv / "bin" / name
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text("#!/bin/sh\n" + script)
    program.chmod(0o755)


def test_mlx_model_and_profile(run, paths, capsys, monkeypatch):
    assert run("pull", "owner/M-8bit") == 1
    assert "llamactl mlx-update" in capsys.readouterr().err

    # Called as: hf download REPO --local-dir DIR
    fake_program(
        paths, "hf", 'mkdir -p "$4"; echo {} >"$4/config.json"; echo x >"$4/a.safetensors"'
    )
    assert run("pull", "owner/M-8bit") == 0
    assert run("pull", "owner/M-8bit") == 1  # never overwrites
    assert shell.models(paths) == [("M-8bit", 2)]

    paths.profile("mlx").parent.mkdir(parents=True)
    paths.profile("mlx").write_text('engine = "mlx"\nmodel = "M-8bit"')
    assert run("use", "mlx") == 0
    capsys.readouterr()
    assert run("show") == 0
    assert "mlx_lm.server --model" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert run("rm", "M-8bit") == 1  # in use
    assert run("use", "default") == 1  # its model is missing
    shell.set_active(paths, "default")
    assert run("rm", "M-8bit") == 0
    assert shell.models(paths) == []


def test_failed_mlx_download_is_not_listed(run, paths):
    fake_program(paths, "hf", 'mkdir -p "$4"; echo {} >"$4/config.json"; exit 1')
    assert run("pull", "owner/M-8bit") == 1
    assert shell.models(paths) == []
