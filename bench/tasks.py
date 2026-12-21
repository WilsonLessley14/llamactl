"""The benchmark tasks: what is asked, and how an answer is judged. No I/O
except reading fixtures. Bump VERSION when any prompt, limit or check changes,
because results from different versions must not be compared."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

VERSION = 1
FIXTURES = Path(__file__).parent / "fixtures"


@dataclass(frozen=True)
class Answer:
    text: str
    tool_calls: list[dict]  # {"name": str, "arguments": str}


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    max_tokens: int
    # Returns Python source to run (exit 0 = pass), or raises Rejected.
    # None means the answer has already passed.
    check: Callable[[Answer], str | None]
    thinking: bool = False
    tools: tuple[dict, ...] = ()
    rounds: int | None = None  # None: every round


class Rejected(Exception):
    """The answer is wrong without needing to run anything."""


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


def code_block(text: str) -> str:
    """The last fenced block, or the whole text if there is none."""
    blocks = re.findall(r"```[\w+-]*\n(.*?)```", text, re.DOTALL)
    return blocks[-1] if blocks else text


# --- debug ------------------------------------------------------------------

DEBUG_TESTS = """
def order(items):
    return [i for i, _ in sorted(items, key=lambda pair: pair[1])]
abcde = [(c, i) for i, c in enumerate("abcde")]
for source in range(5):
    for target in range(5):
        expected = list("abcde")
        expected.insert(target, expected.pop(source))
        result = positions_after_move(abcde, source, target)
        assert [i for i, _ in result] == list("abcde")
        assert sorted(p for _, p in result) == list(range(5)), (source, target, result)
        assert order(result) == expected, (source, target, result)
"""


def check_debug(answer: Answer) -> str:
    return code_block(answer.text) + DEBUG_TESTS


# --- write ------------------------------------------------------------------

WRITE_PROMPT = """Write a Python module with one class, `Board`, an in-memory kanban board. \
Use only the standard library.

- `Board(columns)`: takes a list of column names. Raise `ValueError` if it is empty or has duplicates.
- `add(column, title)`: add a task at the end of the column and return its integer id. Ids start \
at 1 and are never reused. Raise `ValueError` if the title is empty or only whitespace.
- `move(task_id, column, position=None)`: move the task to that column at a 0-based position, or \
to the end if `position` is None. The position counts places in the column after the task has been \
taken out of its old place. Raise `IndexError` if it is negative or beyond the end. A failed move \
changes nothing.
- `remove(task_id)`: delete the task and return its title.
- `tasks(column)`: return a list of `(id, title)` tuples in order.
- `find(text)`: return the ids of tasks whose title contains the text, ignoring case, in \
ascending order.

Raise `KeyError` for an unknown task id or column. Give every method a docstring. Reply with the \
code only, in one block."""

WRITE_TESTS = """
def raises(error, call, *args):
    try:
        call(*args)
    except error:
        return
    raise AssertionError((error, args))
raises(ValueError, Board, [])
raises(ValueError, Board, ["a", "a"])
b = Board(["todo", "done"])
assert [b.add("todo", t) for t in ("Alpha", "beta", "ALPHABET")] == [1, 2, 3]
raises(ValueError, b.add, "todo", "  ")
raises(KeyError, b.add, "nope", "x")
b.move(1, "todo", 2)
assert [i for i, _ in b.tasks("todo")] == [2, 3, 1]
raises(IndexError, b.move, 1, "todo", 3)
raises(IndexError, b.move, 1, "done", 1)
raises(IndexError, b.move, 1, "done", -1)
raises(KeyError, b.move, 1, "nope")
raises(KeyError, b.move, 99, "done")
assert [i for i, _ in b.tasks("todo")] == [2, 3, 1]
b.move(3, "done")
b.move(2, "done", 0)
assert b.tasks("done") == [(2, "beta"), (3, "ALPHABET")]
assert b.find("alpha") == [1, 3]
assert b.remove(3) == "ALPHABET"
raises(KeyError, b.remove, 3)
raises(KeyError, b.tasks, "nope")
assert b.add("done", "new") == 4
"""


def check_write(answer: Answer) -> str:
    return code_block(answer.text) + WRITE_TESTS


# --- rewrite ----------------------------------------------------------------


def check_rewrite(answer: Answer) -> None:
    expected = fixture("store.py").replace("TaskStore", "TaskRepository")
    if code_block(answer.text).strip() != expected.strip():
        raise Rejected("rewritten file differs from the expected one")


# --- edit -------------------------------------------------------------------

EDIT_TOOL = {
    "type": "function",
    "function": {
        "name": "edit",
        "description": "Edit a file by exact text replacement. Every oldText must match exactly "
        "one place in the file.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "oldText": {"type": "string"},
                            "newText": {"type": "string"},
                        },
                        "required": ["oldText", "newText"],
                    },
                },
            },
            "required": ["path", "edits"],
        },
    },
}

EDIT_TESTS = """
def rejected(call, *args):
    try:
        call(*args)
    except ValidationError:
        return True
    return False
assert MAX_TITLE_LENGTH == 120 and MAX_COLUMN_NAME_LENGTH == 40
assert validate_title("  padded  ") == "padded"
assert rejected(validate_title, "   ") and rejected(validate_title, "")
assert validate_title(" " * 50 + "x" * 120) == "x" * 120
assert rejected(validate_title, "x" * 121)
assert validate_column_name("  a", []) == "  a"
assert validate_position(0, 1) == 0 and rejected(validate_position, 1, 1)
"""


def apply_edits(source: str, edits: list[dict]) -> str:
    for edit in edits:
        if (count := source.count(edit["oldText"])) != 1:
            raise Rejected(f"oldText matches {count} places")
        source = source.replace(edit["oldText"], edit["newText"])
    return source


def check_edit(answer: Answer) -> str:
    if [call["name"] for call in answer.tool_calls] != ["edit"]:
        raise Rejected(f"expected one edit call, got {[c['name'] for c in answer.tool_calls]}")
    try:
        arguments = json.loads(answer.tool_calls[0]["arguments"])
        if arguments["path"] != "validation.py":
            raise Rejected("edited the wrong file")
        return apply_edits(fixture("validation.py"), arguments["edits"]) + EDIT_TESTS
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise Rejected(f"malformed edit call: {error!r}") from error


# --- long context -----------------------------------------------------------

LONG_12K = ("shell_ops", "core_queries", "shell_db")
# Starts with a different file, so the 12K prompt is not a cached prefix of it.
LONG_32K = ("tui_mod", "cli_mod", "tui_input", "tui_widgets_board", "tui_widgets_dialog", *LONG_12K)


def long_prompt(files: tuple[str, ...]) -> str:
    sources = "\n\n".join(f"=== {name}.rs ===\n{fixture(f'kanban/{name}.rs')}" for name in files)
    return (
        f"{sources}\n\n=== end of files ===\n\nAnswer from the code above. In about 150 words, "
        "explain what `remove_column` does with the column's tasks when the orphan action is "
        "`MoveToFirst`. Name the error it returns for a board's last column, and the function it "
        "uses to renumber positions."
    )


def check_long(answer: Answer) -> None:
    for name in ("CannotDeleteLastColumn", "recompute_positions"):
        if name not in answer.text:
            raise Rejected(f"answer does not mention {name}")


def all_tasks() -> list[Task]:
    return [
        Task(
            "debug",
            "This function has a bug: moving the first of five items to the last place gives two "
            "items the same position. Find the cause, then reply with the whole corrected "
            f"function in one code block.\n\n```python\n{fixture('positions.py')}```",
            8192,
            check_debug,
            thinking=True,
            rounds=1,  # minutes of thinking, and greedy answers repeat exactly
        ),
        Task("write", WRITE_PROMPT, 1500, check_write),
        Task(
            "rewrite",
            "Rename the class `TaskStore` to `TaskRepository` everywhere in this file, including "
            "docstrings. Change nothing else. Reply with the complete file in one code block.\n\n"
            f"```python\n{fixture('store.py')}```",
            1500,
            check_rewrite,
        ),
        Task(
            "edit",
            "Change `validation.py` with one call to the edit tool. Titles may be at most 120 "
            "characters. `validate_title` must strip surrounding whitespace first, then check and "
            "return the stripped title. Leave everything else as it is.\n\n"
            f"validation.py:\n```python\n{fixture('validation.py')}```",
            800,
            check_edit,
            tools=(EDIT_TOOL,),
        ),
        Task("long-12k", long_prompt(LONG_12K), 400, check_long),
        # Reading 32K tokens takes minutes and varies little, so once is enough.
        Task("long-32k", long_prompt(LONG_32K), 400, check_long, rounds=1),
    ]
