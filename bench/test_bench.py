import json

import pytest

from bench import results, tasks
from bench.tasks import Answer, Rejected

TASKS = {task.name: task for task in tasks.all_tasks()}


def passes(program: str) -> bool:
    try:
        exec(compile(program, "answer", "exec"), {"__name__": "answer"})  # noqa: S102
    except AssertionError:
        return False
    return True


def text(answer: str) -> Answer:
    return Answer(answer, [])


def test_debug_check_tells_fixed_from_buggy():
    buggy = tasks.fixture("positions.py")
    fixed = buggy.replace("source < position < target", "source < position <= target")
    assert not passes(tasks.check_debug(text(buggy)))
    assert passes(tasks.check_debug(text(f"The cause is...\n```python\n{fixed}```")))


BOARD = """
class Board:
    def __init__(self, columns):
        if not columns or len(set(columns)) != len(columns):
            raise ValueError
        self.columns, self.titles, self.last = {c: [] for c in columns}, {}, 0
    def add(self, column, title):
        items = self.columns[column]
        if not title.strip():
            raise ValueError
        self.last += 1
        self.titles[self.last] = title
        items.append(self.last)
        return self.last
    def move(self, task_id, column, position=None):
        self.titles[task_id]
        target = self.columns[column]
        size = len(target) - (task_id in target)
        position = size if position is None else position
        if not 0 <= position <= size:
            raise IndexError
        for items in self.columns.values():
            if task_id in items:
                items.remove(task_id)
        target.insert(position, task_id)
    def remove(self, task_id):
        title = self.titles.pop(task_id)
        for items in self.columns.values():
            if task_id in items:
                items.remove(task_id)
        return title
    def tasks(self, column):
        return [(i, self.titles[i]) for i in self.columns[column]]
    def find(self, text):
        return sorted(i for i, t in self.titles.items() if text.lower() in t.lower())
"""


def test_write_check():
    assert passes(tasks.check_write(text(f"```python\n{BOARD}```")))
    assert not passes(tasks.check_write(text(BOARD.replace("<= size", "<= size + 1"))))


def test_rewrite_check():
    good = tasks.fixture("store.py").replace("TaskStore", "TaskRepository")
    tasks.check_rewrite(text(f"```python\n{good}```"))
    with pytest.raises(Rejected):
        tasks.check_rewrite(text(tasks.fixture("store.py")))


def edit(*edits, path="validation.py", name="edit"):
    pairs = [{"oldText": old, "newText": new} for old, new in edits]
    arguments = json.dumps({"path": path, "edits": pairs})
    return Answer("", [{"name": name, "arguments": arguments}])


LIMIT = ("MAX_TITLE_LENGTH = 200", "MAX_TITLE_LENGTH = 120")
STRIP = ("    if not title:\n", "    title = title.strip()\n    if not title:\n")


def test_edit_check():
    assert passes(tasks.check_edit(edit(LIMIT, STRIP)))
    assert not passes(tasks.check_edit(edit(LIMIT)))


@pytest.mark.parametrize(
    "answer",
    [
        text("I changed it"),
        edit(LIMIT, STRIP, name="write"),
        edit(LIMIT, path="other.py"),
        edit(("not there", "x")),
        edit(("    if not name:\n", "x"), ("return", "x")),  # ambiguous
        Answer("", [{"name": "edit", "arguments": "{broken"}]),
        Answer("", [{"name": "edit", "arguments": "[]"}]),
    ],
)
def test_edit_check_rejects(answer):
    with pytest.raises(Rejected):
        tasks.check_edit(answer)


def test_long_check():
    tasks.check_long(text("CannotDeleteLastColumn ... `recompute_positions`"))
    with pytest.raises(Rejected):
        tasks.check_long(text("recompute_positions"))


def test_long_prompts_do_not_share_a_prefix():
    assert TASKS["long-12k"].prompt[:30] != TASKS["long-32k"].prompt[:30]


def chunk(delta=None, **extra):
    choices = [{"delta": delta, "finish_reason": extra.pop("finish", None)}] if delta else []
    return b"data: " + json.dumps({"choices": choices, **extra}).encode() + b"\n"


def test_read_stream():
    call = {"index": 0, "function": {"name": "edit", "arguments": '{"a"'}}
    rest = {"index": 0, "function": {"arguments": ": 1}"}}
    reply = results.read_stream(
        [
            (1.0, chunk({"role": "assistant", "content": None})),
            (2.0, chunk({"reasoning_content": "hmm"})),
            (3.0, chunk({"content": "hi"})),
            (4.0, chunk({"tool_calls": [call]})),
            (6.0, chunk({"tool_calls": [rest]}, finish="tool_calls")),
            (6.5, b"\n"),
            (
                7.0,
                chunk(
                    usage={"prompt_tokens": 100, "completion_tokens": 9},
                    timings={"draft_n": 5, "draft_n_accepted": 4},
                ),
            ),
            (7.0, b"data: [DONE]\n"),
        ]
    )
    assert reply.answer == Answer("hi", [{"name": "edit", "arguments": '{"a": 1}'}])
    assert reply.finish_reason == "tool_calls"
    measured = results.measurements(reply)
    assert measured["first_token_s"] == 2.0 and measured["prompt_tok_s"] == 50.0
    assert measured["output_tok_s"] == 2.0  # 8 tokens after the first, in 4 s
    assert measured["draft_accepted"] == 4


@pytest.mark.parametrize("events", [[], [(1.0, chunk(error={"message": "too long"}))]])
def test_read_stream_rejects_bad_replies(events):
    with pytest.raises(ValueError):
        results.read_stream(events)


def test_parse_footprint():
    assert results.parse_footprint_gb("    phys_footprint: 9880 MB\n") == 9.9
    assert results.parse_footprint_gb("    phys_footprint: 29 GB\n") == 29
    assert results.parse_footprint_gb("") == ""


def test_portable_flags():
    assert results.portable_flags({"m": "/Users/x/a.gguf"}, "/Users/x") == '{"m": "~/a.gguf"}'


def test_summary():
    row = {"task": "edit", "profile": "a", "output_tok_s": "10", "total_s": "4", "passed": "yes"}
    failed = row | {"output_tok_s": "", "total_s": "", "passed": "no"}
    table = results.summary([row, row | {"output_tok_s": "20"}, failed, failed | {"profile": "b"}])
    assert "| edit | 15.0 tok/s, 4s, 2/3 ok | failed, 0/1 ok |" in table
