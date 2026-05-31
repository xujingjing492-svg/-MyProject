"""Three-layer context compression system.

Layer 1 - Full:     all messages verbatim, all task details, all protocol states
Layer 2 - Summary:  compressed older messages (last-N full + summary of rest),
                    current task statuses only
Layer 3 - KeyFacts: only essential facts — active tasks, pending approvals,
                    key decisions, recent conclusions

修复内容（v2）：
  1. get_layer2 的 message 字段读取加容错（KeyError → 静默跳过）
  2. inbox_dir 实装：_load_inbox_messages() 读取 Agent 收件箱
  3. get_layer3 的 pending_protocols 判断加类型保护
  4. 新增 to_llm_context()：将三层上下文转换为 llm.py 期望的格式
  5. 新增 get_inbox_summary()：供 Agent 在对话中感知未读消息
"""

import json
import threading
from pathlib import Path
from typing import Optional


class ContextManager:
    SUMMARY_WINDOW = 5          # Layer2 保留最近几条完整消息
    KEYFACT_MAX_TASKS = 10      # Layer3 最多展示活跃任务数
    KEYFACT_MAX_DECISIONS = 5   # Layer3 最多展示最近决策数

    def __init__(self, task_dir: str, inbox_dir: str):
        self.task_dir = Path(task_dir)
        self.inbox_dir = Path(inbox_dir)
        self._decisions: list[dict] = []
        self._lock = threading.Lock()

    # ═══════════════════════════════════════════════════════════════
    # 决策记录
    # ═══════════════════════════════════════════════════════════════

    def record_decision(self, decision: dict):
        """记录一条决策，自动限制总数上限为 50 条"""
        with self._lock:
            self._decisions.append(decision)
            if len(self._decisions) > 50:
                self._decisions = self._decisions[-50:]

    # ═══════════════════════════════════════════════════════════════
    # Layer 1：完整上下文
    # ═══════════════════════════════════════════════════════════════

    def get_layer1(self, agent: str, messages: list[dict]) -> dict:
        """
        返回全量上下文，适合短对话或关键决策节点。
        包含：完整消息历史、所有任务详情、所有决策记录。
        """
        tasks = self._load_tasks()
        inbox = self._load_inbox_messages(agent)
        return {
            "layer": 1,
            "agent": agent,
            "messages": messages,
            "inbox_messages": inbox,
            "tasks": tasks,
            "decisions": list(self._decisions),
        }

    # ═══════════════════════════════════════════════════════════════
    # Layer 2：摘要上下文
    # ═══════════════════════════════════════════════════════════════

    def get_layer2(self, agent: str, messages: list[dict]) -> dict:
        """
        返回压缩上下文，适合中等长度对话。
        较旧的消息被聚合为摘要块，仅保留最近 SUMMARY_WINDOW 条完整消息。
        """
        tasks = self._load_tasks()
        inbox = self._load_inbox_messages(agent)

        # 任务摘要（只保留关键字段，避免 token 浪费）
        task_summary = [
            {
                "id": t.get("id", "unknown"),
                "name": t.get("name", ""),
                "status": t.get("status", "unknown"),
                "assigned": t.get("assigned_to"),
            }
            for t in tasks
        ]

        # 消息压缩：较旧的消息聚合为一个摘要块
        if len(messages) <= self.SUMMARY_WINDOW:
            msg_summary = messages
        else:
            older = messages[:-self.SUMMARY_WINDOW]
            recent = messages[-self.SUMMARY_WINDOW:]

            # ── 修复1：字段读取加容错 ──────────────────────────
            older_types = list({
                m["type"] for m in older
                if isinstance(m, dict) and "type" in m   # 原来没有 isinstance 和 key 检查
            })
            older_froms = list({
                m["from"] for m in older
                if isinstance(m, dict) and "from" in m   # 原来没有容错，会 KeyError
            })

            msg_summary = [
                {
                    "_summary": True,
                    "count": len(older),
                    "types": older_types,
                    "from_agents": older_froms,
                }
            ] + recent

        return {
            "layer": 2,
            "agent": agent,
            "messages": msg_summary,
            "inbox_unread_count": len(inbox),   # 新增：让 Agent 感知到有未读消息
            "tasks": task_summary,
            "decisions": self._decisions[-10:],
        }

    # ═══════════════════════════════════════════════════════════════
    # Layer 3：关键事实
    # ═══════════════════════════════════════════════════════════════

    def get_layer3(self, agent: str, messages: list[dict]) -> dict:
        """
        返回最精简的关键事实，适合 token 预算极度受限的场景。
        只包含：活跃任务、待审批协议、近期决策。
        """
        tasks = self._load_tasks()

        active_tasks = [
            t for t in tasks
            if t.get("status") in ("ready", "in_progress", "blocked")
        ]

        # ── 修复3：pending_protocols 加类型保护 ───────────────
        pending_protocols = []
        for m in messages:
            if not isinstance(m, dict):
                continue
            protocol = m.get("protocol")
            # 原来：(m.get("protocol") or {}).get("state")
            # 如果 protocol 是字符串，or {} 不会触发，.get() 会 AttributeError
            if isinstance(protocol, dict) and protocol.get("state") == "pending":
                pending_protocols.append(m)

        return {
            "layer": 3,
            "agent": agent,
            "active_tasks": active_tasks[:self.KEYFACT_MAX_TASKS],
            "pending_approvals": pending_protocols,
            "recent_decisions": self._decisions[-self.KEYFACT_MAX_DECISIONS:],
        }

    # ═══════════════════════════════════════════════════════════════
    # 统一入口
    # ═══════════════════════════════════════════════════════════════

    def get_context(
            self,
            agent: str,
            messages: list[dict],
            layer: int = 2,
    ) -> dict:
        """根据 layer 参数返回对应层级的上下文"""
        if layer == 1:
            return self.get_layer1(agent, messages)
        elif layer == 2:
            return self.get_layer2(agent, messages)
        else:
            return self.get_layer3(agent, messages)

    # ═══════════════════════════════════════════════════════════════
    # 新增：转换为 llm.py 期望的格式
    # ═══════════════════════════════════════════════════════════════

    def to_llm_context(
            self,
            agent: str,
            messages: list[dict],
            layer: int = 2,
            rag_docs: Optional[list[str]] = None,
    ) -> dict:
        """
        将上下文转换为 llm.py chat() 方法期望的 context 参数格式。

        llm.py 的 chat() 期望：
            context = {
                "retrieved_docs": ["doc text 1", "doc text 2", ...],
                "metadata": { ... }
            }

        此方法将三层上下文压缩为可注入 prompt 的文档列表，
        并可附加外部 RAG 检索结果（rag_docs）。

        使用示例（在 agent 中调用）：
            ctx = context_manager.to_llm_context(
                agent="hr",
                messages=self.message_bus.get_messages("hr"),
                layer=2,
                rag_docs=rag_engine.retrieve("员工张三的假期余额"),
            )
            response = llm.chat("hr", user_input, context=ctx)
        """
        raw_ctx = self.get_context(agent, messages, layer)

        # 将结构化上下文序列化为可读文档块，注入给 LLM
        context_docs = []

        # 1. 任务状态摘要
        tasks = raw_ctx.get("tasks") or raw_ctx.get("active_tasks", [])
        if tasks:
            task_lines = []
            for t in tasks:
                task_lines.append(
                    f"  - [{t.get('status', '?')}] {t.get('name', t.get('id', 'unknown'))}"
                    + (f" (assigned: {t['assigned']})" if t.get("assigned") else "")
                )
            context_docs.append(
                "## Current Task Status\n" + "\n".join(task_lines)
            )

        # 2. 最近决策
        decisions = raw_ctx.get("recent_decisions") or raw_ctx.get("decisions", [])
        if decisions:
            dec_lines = [
                f"  - {d.get('summary', json.dumps(d, ensure_ascii=False)[:100])}"
                for d in decisions[-5:]
            ]
            context_docs.append(
                "## Recent Decisions\n" + "\n".join(dec_lines)
            )

        # 3. 待审批事项
        pending = raw_ctx.get("pending_approvals", [])
        if pending:
            context_docs.append(
                f"## Pending Approvals\n  - {len(pending)} item(s) awaiting approval."
            )

        # 4. 外部 RAG 检索结果（来自 rag_engine）
        if rag_docs:
            context_docs.extend(rag_docs)

        return {
            "retrieved_docs": context_docs,
            "metadata": {
                "agent": agent,
                "layer": layer,
                "task_count": len(tasks),
                "decision_count": len(decisions),
                "pending_count": len(pending),
                "rag_doc_count": len(rag_docs) if rag_docs else 0,
            },
        }

    # ═══════════════════════════════════════════════════════════════
    # 新增：读取 Agent 收件箱（原 inbox_dir 完全未使用）
    # ═══════════════════════════════════════════════════════════════

    def _load_inbox_messages(self, agent: str) -> list[dict]:
        """
        读取指定 Agent 的收件箱消息。
        约定目录结构：data/inboxes/{agent_name}/*.json
        """
        agent_inbox = self.inbox_dir / agent
        if not agent_inbox.exists():
            return []

        messages = []
        for fp in sorted(agent_inbox.glob("*.json")):
            try:
                msg = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(msg, dict):
                    messages.append(msg)
            except (json.JSONDecodeError, OSError):
                pass
        return messages

    def get_inbox_summary(self, agent: str) -> dict:
        """
        返回 Agent 收件箱摘要，供对话开始时快速感知未读消息。

        返回格式：
            {
                "agent": "hr",
                "unread_count": 3,
                "senders": ["finance", "orchestrator"],
                "subjects": ["Budget approval needed", ...]
            }
        """
        msgs = self._load_inbox_messages(agent)
        return {
            "agent": agent,
            "unread_count": len(msgs),
            "senders": list({m.get("from", "unknown") for m in msgs}),
            "subjects": [m.get("subject", m.get("type", "no subject")) for m in msgs[:5]],
        }

    # ═══════════════════════════════════════════════════════════════
    # 内部工具
    # ═══════════════════════════════════════════════════════════════

    def _load_tasks(self) -> list[dict]:
        """从 task_dir 加载所有任务 JSON 文件"""
        result = []
        if not self.task_dir.exists():
            return result
        for fp in self.task_dir.glob("*.json"):
            try:
                data = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    result.append(data)
            except (json.JSONDecodeError, OSError):
                pass
        return result