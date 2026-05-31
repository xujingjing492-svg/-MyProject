"""JSONL append-only MessageBus for inter-agent communication."""

import json
import uuid
import threading
from datetime import datetime
from pathlib import Path


class MessageBus:
    def __init__(self, inbox_dir: str):
        self.inbox_dir = Path(inbox_dir)
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.Lock] = {}
        self._global_lock = threading.Lock()
        self._offsets: dict[str, int] = {}

    def _get_lock(self, agent: str) -> threading.Lock:
        with self._global_lock:
            if agent not in self._locks:
                self._locks[agent] = threading.Lock()
            return self._locks[agent]

    def _inbox_path(self, agent: str) -> Path:
        return self.inbox_dir / f"{agent}.jsonl"

    def send(self, from_agent: str, to_agent: str, msg_type: str,
             payload: dict, protocol: dict | None = None) -> dict:
        msg = {
            "id": uuid.uuid4().hex[:12],
            "from": from_agent,
            "to": to_agent,
            "type": msg_type,
            "payload": payload,
            "timestamp": datetime.now().isoformat(),
            "protocol": protocol,
        }
        lock = self._get_lock(to_agent)
        with lock:
            with open(self._inbox_path(to_agent), "a", encoding="utf-8") as f:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")
        return msg

    def broadcast(self, from_agent: str, msg_type: str,
                  payload: dict, protocol: dict | None = None,
                  recipients: list[str] | None = None) -> list[dict]:
        msgs = []
        for agent in (recipients or []):
            m = self.send(from_agent, agent, msg_type, payload, protocol)
            msgs.append(m)
        return msgs

    def read_inbox(self, agent: str, offset: int = 0) -> list[dict]:
        path = self._inbox_path(agent)
        if not path.exists():
            return []
        lock = self._get_lock(agent)
        with lock:
            lines = path.read_text(encoding="utf-8").splitlines()
        msgs = []
        for line in lines[offset:]:
            line = line.strip()
            if line:
                msgs.append(json.loads(line))
        return msgs

    def get_new_messages(self, agent: str) -> list[dict]:
        offset = self._offsets.get(agent, 0)
        msgs = self.read_inbox(agent, offset)
        self._offsets[agent] = offset + len(msgs)
        return msgs

    def reset_offsets(self):
        self._offsets.clear()
