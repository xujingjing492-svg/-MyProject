"""TaskManager with JSON persistence and dependency DAG (blockedBy)."""

import json
import uuid
import threading
from pathlib import Path


class TaskManager:
    def __init__(self, task_dir: str):
        self.task_dir = Path(task_dir)
        self.task_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _task_path(self, task_id: str) -> Path:
        return self.task_dir / f"{task_id}.json"

    def create_task(self, name: str, assigned_to: str,
                    blocked_by: list[str] | None = None,
                    metadata: dict | None = None) -> dict:
        task_id = uuid.uuid4().hex[:10]
        blocked_by = blocked_by or []
        task = {
            "id": task_id,
            "name": name,
            "status": "blocked" if blocked_by else "ready",
            "assigned_to": assigned_to,
            "blocked_by": blocked_by,
            "result": None,
            "metadata": metadata or {},
        }
        with self._lock:
            self._task_path(task_id).write_text(
                json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
        return task

    def update_task(self, task_id: str, **updates) -> dict | None:
        with self._lock:
            path = self._task_path(task_id)
            if not path.exists():
                return None
            task = json.loads(path.read_text(encoding="utf-8"))
            task.update(updates)
            # Re-evaluate blocked status
            if task["blocked_by"]:
                remaining = [b for b in task["blocked_by"]
                             if self._task_status(b) != "completed"]
                task["blocked_by"] = remaining
                task["status"] = "ready" if not remaining else "blocked"
            path.write_text(
                json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
            return task

    def complete_task(self, task_id: str, result: dict | None = None) -> dict | None:
        task = self.update_task(task_id, status="completed", result=result)
        if task:
            self._unblock_dependents(task_id)
        return task

    def _unblock_dependents(self, completed_id: str):
        for fp in self.task_dir.glob("*.json"):
            try:
                t = json.loads(fp.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if completed_id in t.get("blocked_by", []):
                remaining = [b for b in t["blocked_by"]
                             if self._task_status(b) != "completed"]
                t["blocked_by"] = remaining
                t["status"] = "ready" if not remaining else "blocked"
                fp.write_text(
                    json.dumps(t, ensure_ascii=False, indent=2), encoding="utf-8")

    def _task_status(self, task_id: str) -> str | None:
        path = self._task_path(task_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))["status"]
        except (json.JSONDecodeError, KeyError, OSError):
            return None

    def get_task(self, task_id: str) -> dict | None:
        path = self._task_path(task_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def get_ready_tasks(self, agent: str | None = None) -> list[dict]:
        result = []
        for fp in self.task_dir.glob("*.json"):
            try:
                t = json.loads(fp.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if t["status"] == "ready":
                if agent is None or t.get("assigned_to") == agent:
                    result.append(t)
        return result

    def get_all_tasks(self) -> list[dict]:
        result = []
        for fp in self.task_dir.glob("*.json"):
            try:
                result.append(json.loads(fp.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                pass
        return result

    def fail_task(self, task_id: str, reason: str = "") -> dict | None:
        return self.update_task(task_id, status="failed",
                                result={"error": reason})
