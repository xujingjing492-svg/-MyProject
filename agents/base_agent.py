"""BaseAgent — threaded agent with inbox-driven loop."""

import threading
import time
import traceback
from typing import Callable


class BaseAgent:
    def __init__(self, name: str, bus, context_mgr, task_mgr,
                 bg_executor, protocol, llm, skill_registry,
                 tools: dict | None = None,
                 tick_interval: float = 0.5):
        self.name = name
        self.bus = bus
        self.ctx = context_mgr
        self.tm = task_mgr
        self.bg = bg_executor
        self.proto = protocol
        self.llm = llm
        self.skills = skill_registry
        self.tools = tools or {}
        self.tick = tick_interval
        self._running = False
        self._thread: threading.Thread | None = None
        self._pending_actions: list[Callable] = []

    # ── lifecycle ───────────────────────────────────────────────────

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._run_loop,
                                        name=f"agent-{self.name}",
                                        daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False

    def join(self, timeout: float = 5.0):
        if self._thread:
            self._thread.join(timeout)

    # ── main loop ───────────────────────────────────────────────────

    def _run_loop(self):
        while self._running:
            try:
                self._tick_cycle()
            except Exception:
                traceback.print_exc()
            time.sleep(self.tick)

    def _tick_cycle(self):
        # 1. Execute any queued actions
        while self._pending_actions:
            action = self._pending_actions.pop(0)
            try:
                action()
            except Exception:
                traceback.print_exc()

        # 2. Read new inbox messages
        messages = self.bus.get_new_messages(self.name)

        # 3. Get compressed context
        all_msgs = self.bus.read_inbox(self.name)
        context = self.ctx.get_context(self.name, all_msgs, layer=2)

        # 4. Process each new message
        for msg in messages:
            self._handle_message(msg, context)

    # ── message dispatch ────────────────────────────────────────────

    def _handle_message(self, msg: dict, context: dict):
        msg_type = msg.get("type", "")
        handler = {
            "background_result": self._on_background_result,
            "background_failed": self._on_background_failed,
            "protocol_request": self._on_protocol_request,
            "protocol_response": self._on_protocol_response,
            "task_assignment": self._on_task_assignment,
            "query": self._on_query,
            "shutdown": self._on_shutdown,
        }.get(msg_type, self._on_other)
        handler(msg, context)

    # ── default handlers (override in subclasses) ───────────────────

    def _on_background_result(self, msg, ctx):
        task_id = msg["payload"].get("task_id")
        result = msg["payload"].get("result")
        print(f"  [{self.name}] Background task {task_id} completed: {result}")

    def _on_background_failed(self, msg, ctx):
        task_id = msg["payload"].get("task_id")
        error = msg["payload"].get("error")
        print(f"  [{self.name}] Background task {task_id} FAILED: {error}")

    def _on_protocol_request(self, msg, ctx):#多agent协议请求
        proto = msg.get("protocol", {})
        request_id = proto.get("request_id", "")
        ptype = proto.get("type", "")
        state = proto.get("state", "")
        print(f"  [{self.name}] Protocol request: {ptype} [{state}] id={request_id}")

    def _on_protocol_response(self, msg, ctx):#打印协议返回
        proto = msg.get("protocol", {})
        print(f"  [{self.name}] Protocol response: {proto}")

    def _on_task_assignment(self, msg, ctx):  #典型任务流转
        task_id = msg["payload"].get("task_id")
        task = self.tm.get_task(task_id)
        if task and task["status"] == "ready":
            self.tm.update_task(task_id, status="in_progress")
            print(f"  [{self.name}] Starting task: {task['name']} ({task_id})")

    def _on_query(self, msg, ctx):  #Agent + LLM + Message Bus 闭环
        query = msg["payload"].get("query", "")
        response = self.llm.chat(self.name, f"query: {query}", ctx)
        self.bus.send(self.name, msg["from"], "query_response",
                      {"query": query, "response": response})

    def _on_shutdown(self, msg, ctx):
        print(f"  [{self.name}] Received shutdown signal.")

    def _on_other(self, msg, ctx):
        pass  # Subclasses can override

    # ── helpers ─────────────────────────────────────────────────────

    def send(self, to: str, msg_type: str, payload: dict,#外部封装send
             protocol: dict | None = None):
        return self.bus.send(self.name, to, msg_type, payload, protocol)

    def submit_background(self, task_id: str, func: Callable,   #提交后台任务
                          callback_to: str | None = None, **kw):
        return self.bg.submit(task_id, func, kwargs=kw,
                              reporter=self.name,
                              callback_to=callback_to)

    def request_approval(self, ptype: str, payload: dict) -> dict:   #协议系统
        record = self.proto.create_request(self.name, ptype, payload)  #创建协议请求
        protocol_msg = {
            "request_id": record["request_id"],
            "type": ptype,
            "state": "pending",
        }
        others = [a for a in self.proto.agents if a != self.name]
        self.bus.broadcast(self.name, "protocol_request", payload,    #广播给其他agent
                           protocol=protocol_msg, recipients=others)
        return record

    def vote_approval(self, request_id: str, decision: str, reason: str = ""):
        record = self.proto.vote(request_id, self.name, decision, reason)  #投票机制
        if record and record["state"] in ("approved", "rejected"):
            # Notify initiator
            protocol_msg = {
                "request_id": request_id,
                "type": record["type"],
                "state": record["state"],
            }
            self.bus.send(self.name, record["initiator"],
                          "protocol_response",
                          {"decision": record["state"],
                           "request_id": request_id},
                          protocol=protocol_msg)
        return record  #request → broadcast → vote → consensus → notify initiator
