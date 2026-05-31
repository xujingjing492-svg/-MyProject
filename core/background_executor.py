"""BackgroundExecutor — threaded long-running tasks with result injection."""

import threading
import time
import uuid
from typing import Callable


class BackgroundExecutor:
    def __init__(self, message_bus, task_manager, max_workers: int = 4):
        self.bus = message_bus
        self.tm = task_manager
        self.max_workers = max_workers
        self._sem = threading.Semaphore(max_workers)
        self._futures: dict[str, dict] = {}
        self._lock = threading.Lock()

    def submit(self, task_id: str, func: Callable, args: tuple = (),
               kwargs: dict | None = None, reporter: str = "system",
               callback_to: str | None = None) -> str:
        future_id = uuid.uuid4().hex[:10]
        entry = {
            "future_id": future_id,
            "task_id": task_id,
            "status": "running",
            "result": None,
        }
        with self._lock:
            self._futures[future_id] = entry

        def _worker():
            with self._sem:
                try:
                    result = func(*args, **(kwargs or {}))
                    entry["status"] = "completed"
                    entry["result"] = result
                    self.tm.complete_task(task_id, result)
                    if callback_to:
                        self.bus.send(
                            reporter, callback_to, "background_result",
                            {"future_id": future_id, "task_id": task_id,
                             "result": result})
                except Exception as exc:
                    entry["status"] = "failed"
                    entry["result"] = {"error": str(exc)}
                    self.tm.fail_task(task_id, str(exc))
                    if callback_to:
                        self.bus.send(
                            reporter, callback_to, "background_failed",
                            {"future_id": future_id, "task_id": task_id,
                             "error": str(exc)})

        t = threading.Thread(target=_worker, daemon=True,
                             name=f"bg-{future_id}")
        t.start()
        return future_id

    def get_future(self, future_id: str) -> dict | None:
        with self._lock:
            return self._futures.get(future_id)

    def all_done(self) -> bool:
        with self._lock:
            return all(f["status"] != "running"
                       for f in self._futures.values())

    def await_all(self, timeout: float = 30.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.all_done():
                return
            time.sleep(0.1)
