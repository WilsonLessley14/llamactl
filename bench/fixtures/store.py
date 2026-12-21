import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class Task:
    id: int
    title: str
    column: str = "backlog"
    priority: str = "medium"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class StoreError(Exception):
    """The task file is missing data or cannot be read."""


class TaskStore:
    """Keeps tasks in one JSON file. Every change is written straight away."""

    def __init__(self, path):
        self.path = Path(path)
        self.tasks = {}
        self.next_id = 1
        if self.path.exists():
            self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text())
            self.tasks = {row["id"]: Task(**row) for row in data["tasks"]}
            self.next_id = data["next_id"]
        except (KeyError, TypeError, ValueError) as error:
            raise StoreError(f"cannot read {self.path}: {error}") from error

    def _save(self):
        data = {
            "next_id": self.next_id,
            "tasks": [asdict(task) for task in self.tasks.values()],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent)
        with os.fdopen(handle, "w") as output:
            json.dump(data, output, indent=2)
        os.replace(temporary, self.path)

    def add(self, title, column="backlog", priority="medium"):
        task = Task(self.next_id, title, column, priority)
        self.tasks[task.id] = task
        self.next_id += 1
        self._save()
        return task

    def move(self, task_id, column):
        task = self.get(task_id)
        task.column = column
        self._save()
        return task

    def remove(self, task_id):
        task = self.get(task_id)
        del self.tasks[task_id]
        self._save()
        return task

    def get(self, task_id):
        if task_id not in self.tasks:
            raise StoreError(f"no task with id {task_id}")
        return self.tasks[task_id]

    def in_column(self, column):
        return [task for task in self.tasks.values() if task.column == column]


def open_store(directory):
    """Open the TaskStore in a directory, creating it on the first change."""
    return TaskStore(Path(directory) / "tasks.json")
