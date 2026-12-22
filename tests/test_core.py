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
        ('model = "m"\nengine = "vllm"', "'engine' must be one of"),
        ("[flags]", "'model' must be set"),
        ('model = "../../etc"', "invalid model name"),
        ('model = "m"\nctx-size = 1', "unknown keys: ctx-size"),
        ('model = "m"\nflags = 1', "must be a table"),
        ('model = "m"\n[flags]\nport = 1', "set by llamactl"),
        ('model = "m"\n[flags]\nctx_size = 1', "long server flag"),
        ('model = "m"\n[flags]\nm = "x"', "long server flag"),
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
    assert after["providers"]["llama-cpp"]["models"] == [
        {"id": "default_model", "name": "local", **core.PI_THINKING, "contextWindow": 10}
    ]
    assert "contextWindow" not in str(core.merge_pi_models({}, None))


def test_parse_launchd_pid():
    assert core.parse_launchd_pid('{\n\t"LastExitStatus" = 0;\n\t"PID" = 42;\n};') == 42
    assert core.parse_launchd_pid('{\n\t"LastExitStatus" = 0;\n};') is None


def test_is_running_config():
    assert core.is_running_config("/nix/x/llama-server --a 1 --b\n", ["--a", "1", "--b"])
    assert not core.is_running_config("/nix/x/llama-server --a 1 --b\n", ["--a", "2", "--b"])
    assert not core.is_running_config("/nix/x/llama-server --z --a 1", ["--b"])


def test_mlx_server_args():
    p = core.parse_profile("p", 'engine = "mlx"\nmodel = "M-8bit"\n[flags]\nprompt-cache-size = 2')
    assert core.server_args(p, "/m", "/dash") == [
        "--model", "/m", "--host", core.HOST, "--port", str(core.PORT), "--prompt-cache-size", "2",
    ]  # fmt: skip


def test_is_hf_repo():
    assert core.is_hf_repo("mlx-community/Qwen3.6-27B-8bit")
    for bad in ["https://h/o/r", "../x", "a/b/c", "plain", "a/..", "-o/r"]:
        assert not core.is_hf_repo(bad)


def tool_reply(name, arguments):
    call = {"function": {"name": name, "arguments": arguments}}
    return {"choices": [{"message": {"tool_calls": [call]}}]}


def test_verify_tool_reply():
    core.verify_tool_reply(tool_reply("read", '{"path": "flake.nix"}'))
    for bad in [
        {},
        {"choices": [{"message": {"content": "<tool_call>read"}}]},
        {"choices": [{"message": {"tool_calls": []}}]},
        tool_reply("read", "not json"),
        tool_reply("read", "[]"),
        tool_reply("write", '{"path": "flake.nix"}'),
    ]:
        with pytest.raises(LlamactlError, match="usable tool call"):
            core.verify_tool_reply(bad)


def test_program_of():
    assert core.program_of("/nix/x y/llama-server --model /m --port 1\n") == "/nix/x y/llama-server"


def test_pi_thinking_levels_map_to_template_efforts():
    levels = core.PI_THINKING["thinkingLevelMap"]
    assert {v for v in levels.values() if v} == {"low", "medium", "xhigh"}
    assert levels["high"] == "xhigh"
