"""Turning a streamed reply into numbers, and rows into a summary. No I/O."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from statistics import median

from bench.tasks import Answer, Task

COLUMNS = [
    "run_id", "started_at", "bench_version", "task", "round", "profile", "model", "engine",
    "engine_version", "flags", "chip", "macos", "power", "passed", "note", "prompt_tokens",
    "prompt_tok_s", "first_token_s", "output_tokens", "output_tok_s", "total_s", "draft_tokens",
    "draft_accepted", "footprint_gb", "output_sha",
]  # fmt: skip


@dataclass
class Reply:
    answer: Answer
    first_token_s: float
    total_s: float
    prompt_tokens: int
    output_tokens: int
    finish_reason: str
    last_token_s: float
    timings: dict = field(default_factory=dict)
    raw: str = ""  # thinking, text and tool calls together


def request_body(task: Task, model: str) -> dict:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": task.prompt}],
        "max_tokens": task.max_tokens,
        # Greedy, so the same model gives the same answer under different flags.
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
        "chat_template_kwargs": {"enable_thinking": task.thinking},
    }
    return body | ({"tools": list(task.tools)} if task.tools else {})


def read_stream(events: Iterable[tuple[float, bytes]]) -> Reply:
    """Events are (seconds since the request was sent, one line of the reply)."""
    text, raw, calls = [], [], {}
    first = last = now = 0.0
    usage, timings, finish = {}, {}, ""
    for now, line in events:
        if not line.startswith(b"data: {"):
            continue
        data = json.loads(line[6:])
        if "error" in data:
            raise ValueError(f"server error: {data['error']}")
        usage = data.get("usage") or usage
        timings = data.get("timings") or timings
        for choice in data.get("choices", []):
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            content = delta.get("content") or ""
            # llama.cpp and MLX name the thinking field differently.
            pieces = [delta.get("reasoning_content") or delta.get("reasoning") or "", content]
            text.append(content)
            for part in delta.get("tool_calls") or []:
                call = calls.setdefault(part.get("index", 0), {"name": "", "arguments": ""})
                function = part.get("function") or {}
                for key in call:
                    call[key] += function.get(key) or ""
                    pieces.append(function.get(key) or "")
            if any(pieces):
                raw += pieces
                first, last = first or now, now
    if not usage or not first:
        raise ValueError("the reply was empty or incomplete")
    return Reply(
        Answer("".join(text), list(calls.values())), first, now, usage["prompt_tokens"],
        usage["completion_tokens"], finish, last, timings, "".join(raw),
    )  # fmt: skip


def rate(tokens: float, seconds: float) -> float | str:
    return round(tokens / seconds, 2) if tokens > 0 and seconds > 0 else ""


def measurements(reply: Reply) -> dict:
    """Timed by the client, the same way for every engine."""
    return {
        "prompt_tokens": reply.prompt_tokens,
        "prompt_tok_s": rate(reply.prompt_tokens, reply.first_token_s),
        "first_token_s": round(reply.first_token_s, 2),
        "output_tokens": reply.output_tokens,
        "output_tok_s": rate(reply.output_tokens - 1, reply.last_token_s - reply.first_token_s),
        "total_s": round(reply.total_s, 2),
        "draft_tokens": reply.timings.get("draft_n", ""),
        "draft_accepted": reply.timings.get("draft_n_accepted", ""),
    }


def portable_flags(flags: dict, home: str) -> str:
    return json.dumps(flags).replace(home, "~")


def parse_footprint_gb(output: str) -> float | str:
    match = re.search(r"phys_footprint: ([\d.]+) (KB|MB|GB)", output)
    scale = {"KB": 1e-6, "MB": 1e-3, "GB": 1}
    return round(float(match[1]) * scale[match[2]], 1) if match else ""


def summary(rows: list[dict]) -> str:
    """Median output speed per task and profile, for one benchmark version."""
    profiles = list(dict.fromkeys(row["profile"] for row in rows))
    tasks = list(dict.fromkeys(row["task"] for row in rows))

    def cell(task: str, profile: str) -> str:
        mine = [r for r in rows if r["task"] == task and r["profile"] == profile]
        if not mine:
            return "-"
        speeds = [float(r["output_tok_s"]) for r in mine if r["output_tok_s"]]
        times = [float(r["total_s"]) for r in mine if r["total_s"]]
        passed = sum(r["passed"] == "yes" for r in mine)
        speed = f"{median(speeds):.1f} tok/s" if speeds else "failed"
        seconds = f", {median(times):.0f}s" if times else ""
        return f"{speed}{seconds}, {passed}/{len(mine)} ok"

    lines = [["task", *profiles], ["---"] * (len(profiles) + 1)]
    lines += [[task, *(cell(task, profile) for profile in profiles)] for task in tasks]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)
