"""TeamProtocol FSM — request_id based, pending → approved/rejected.

Supports protocol types:
  - plan_approval: an agent submits a plan for team approval
  - shutdown:      an agent requests system shutdown

State machine:  pending → approved | rejected
Approval policy: unanimous approval from all other registered agents.
"""

import json
import uuid
import threading
from pathlib import Path
from datetime import datetime


class TeamProtocol:
    PROTOCOL_TYPES = ("plan_approval", "shutdown")

    def __init__(self, registered_agents: list[str], protocol_dir: str = "data/protocols"):
        self.agents = set(registered_agents)
        self.protocol_dir = Path(protocol_dir)
        self.protocol_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, request_id: str) -> Path:
        return self.protocol_dir / f"{request_id}.json"

    def create_request(self, from_agent: str, ptype: str,
                       payload: dict) -> dict:
        if ptype not in self.PROTOCOL_TYPES:
            raise ValueError(f"Unknown protocol type: {ptype}")
        request_id = uuid.uuid4().hex[:10]
        record = {
            "request_id": request_id,
            "type": ptype,
            "state": "pending",
            "initiator": from_agent,
            "payload": payload,
            "votes": {},
            "created_at": datetime.now().isoformat(),
            "resolved_at": None,
        }
        with self._lock:
            self._path(request_id).write_text(
                json.dumps(record, ensure_ascii=False, indent=2),
                encoding="utf-8")
        return record

    def vote(self, request_id: str, agent: str, decision: str,
             reason: str = "") -> dict | None:
        """Cast a vote. decision ∈ {approved, rejected}."""
        with self._lock:
            path = self._path(request_id)
            if not path.exists():
                return None
            record = json.loads(path.read_text(encoding="utf-8"))
            if record["state"] != "pending":
                return record
            record["votes"][agent] = {
                "decision": decision, "reason": reason,
                "timestamp": datetime.now().isoformat()
            }
            # Evaluate: all non-initiator agents must approve
            others = self.agents - {record["initiator"]}
            voted = set(record["votes"].keys()) & others
            if voted == others:
                # All others voted — check unanimous
                all_approved = all(
                    v["decision"] == "approved"
                    for a, v in record["votes"].items() if a in others
                )
                record["state"] = "approved" if all_approved else "rejected"
                record["resolved_at"] = datetime.now().isoformat()
            path.write_text(
                json.dumps(record, ensure_ascii=False, indent=2),
                encoding="utf-8")
            return record

    def get_request(self, request_id: str) -> dict | None:
        path = self._path(request_id)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    def get_pending(self) -> list[dict]:
        result = []
        for fp in self.protocol_dir.glob("*.json"):
            try:
                r = json.loads(fp.read_text(encoding="utf-8"))
                if r["state"] == "pending":
                    result.append(r)
            except (json.JSONDecodeError, OSError):
                pass
        return result

    def is_shutdown_approved(self) -> bool:
        for fp in self.protocol_dir.glob("*.json"):
            try:
                r = json.loads(fp.read_text(encoding="utf-8"))
                if (r["type"] == "shutdown" and r["state"] == "approved"):
                    return True
            except (json.JSONDecodeError, OSError):
                pass
        return False
