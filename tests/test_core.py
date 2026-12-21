import pytest

from llamactl import core
from llamactl.core import LlamactlError, RemoteFile

SHA = "f9" * 32


def test_parse_profile_and_render():
    p = core.parse_profile(
        "p", 'model = "M-Q8_0"\n[flags]\nctx-size = 64\nkv-unified = true\nmmap = false\nx-y = 0.1'
    )
    assert core.render_flags(p.flags) == [
        "--ctx-size", "64", "--kv-unified", "--no-mmap", "--x-y", "0.1",
    ]  # fmt: skip
    args = core.server_args(p, "/m.gguf", "/dash")
    assert args[:2] == ["--model", "/m.gguf"]
    assert args[-2:] == ["--x-y", "0.1"]


@pytest.mark.parametrize(
    "text, message",
    [
        ("model = ", "profile 'p'"),
        ("[flags]", "'model' must be set"),
        ('model = "../../etc"', "invalid model name"),
        ('model = "m"\nctx-size = 1', "unknown keys: ctx-size"),
        ('model = "m"\nflags = 1', "must be a table"),
        ('model = "m"\n[flags]\nport = 1', "set by llamactl"),
        ('model = "m"\n[flags]\nctx_size = 1', "long llama-server flag"),
        ('model = "m"\n[flags]\nm = "x"', "long llama-server flag"),
        ('model = "m"\n[flags]\nlora = ["a"]', "string, number or boolean"),
    ],
)
def test_parse_profile_rejects(text, message):
    with pytest.raises(LlamactlError, match=message):
        core.parse_profile("p", text)


@pytest.mark.parametrize(
    "flags, expected",
    [
        ({}, None),
        ({"ctx-size": 0}, None),
        ({"ctx-size": 128000}, 128000),
        ({"ctx-size": 128000, "parallel": 2}, 64000),
        ({"ctx-size": 128000, "parallel": 2, "kv-unified": False}, 64000),
        ({"ctx-size": 128000, "parallel": 2, "kv-unified": True}, 128000),
    ],
)
def test_context_window(flags, expected):
    assert core.context_window(flags) == expected


def test_model_name_from_url():
    base = "https://huggingface.co/o/r/resolve/main/"
    assert (
        core.model_name_from_url(base + "Qwen3.6-27B-Q8_0.gguf?download=true") == "Qwen3.6-27B-Q8_0"
    )


@pytest.mark.parametrize(
    "url",
    [
        "file:///x.gguf",
        "https://h/r/blob/main/x.gguf",
        "https://h/x.bin",
        "https://h/x-00001-of-00002.gguf",
        "https://h/..%2f.gguf",
    ],
)
def test_model_name_from_url_rejects(url):
    with pytest.raises(LlamactlError):
        core.model_name_from_url(url)


def test_parse_remote_file():
    headers = f'HTTP/2 302\r\ncontent-length: 9\r\nX-Linked-Size: 123\r\nx-linked-etag: "{SHA}"\r\n'
    assert core.parse_remote_file(headers) == RemoteFile(123, SHA)
    assert core.parse_remote_file("HTTP/2 200\r\ncontent-length: 9\r\n") == RemoteFile(None, None)


def test_check_download():
    core.check_download(True, 5, SHA, RemoteFile(5, SHA))
    core.check_download(True, 5, None, RemoteFile(None, None))
    for bad in [(False, 5, SHA), (True, 4, SHA), (True, 5, "00")]:
        with pytest.raises(LlamactlError):
            core.check_download(*bad, RemoteFile(5, SHA))


def test_check_disk_space():
    core.check_disk_space(5, 5)
    with pytest.raises(LlamactlError):
        core.check_disk_space(6, 5)


def test_merge_pi_models_keeps_other_providers():
    before = {"x": 1, "providers": {"other": {"a": 1}, "llama-cpp": {"old": 1}}}
    after = core.merge_pi_models(before, 10)
    assert after["x"] == 1 and after["providers"]["other"] == {"a": 1}
    assert after["providers"]["llama-cpp"]["models"] == [{"id": "local", "contextWindow": 10}]
    assert core.merge_pi_models({}, None)["providers"]["llama-cpp"]["models"] == [{"id": "local"}]


def test_parse_launchd_pid():
    assert core.parse_launchd_pid('{\n\t"LastExitStatus" = 0;\n\t"PID" = 42;\n};') == 42
    assert core.parse_launchd_pid('{\n\t"LastExitStatus" = 0;\n};') is None


def test_is_running_config():
    assert core.is_running_config("/nix/x/llama-server --a 1 --b\n", ["--a", "1", "--b"])
    assert not core.is_running_config("/nix/x/llama-server --a 1 --b\n", ["--a", "2", "--b"])
    assert not core.is_running_config("/nix/x/llama-server --z --a 1", ["--b"])
