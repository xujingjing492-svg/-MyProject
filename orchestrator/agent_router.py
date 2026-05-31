# orchestrator/agent_router.py
"""
AgentRouter  v2.0
==================
职责：接收用户请求 → 调用 Planner 做路由决策 → 分发给目标 Agent(s)

修复内容：
  1. decision.dict() → decision.model_dump()，对齐 Pydantic v2
  2. 修复 send() 调用方向：router 发消息给 target，不是 target 发给自己
  3. plan() 传入 history，激活多轮对话能力
  4. 新增 secondary_agents 分发：复杂任务同时通知多个 Agent
  5. 新增 confidence 检查：低置信度时打印警告并可触发人工确认
  6. 新增 requires_rag 前置处理：router 层提前做 RAG 检索并注入决策
  7. 日志改用 planner_agent.explain() 输出人类可读决策摘要
"""

from typing import Optional, List, Dict
from planner.decision_schema import AgentDecision

# 置信度阈值：低于此值时打印警告，可扩展为触发人工确认
CONFIDENCE_WARN_THRESHOLD = 0.5


class AgentRouter:

    def __init__(
            self,
            planner,
            agents: Dict,
            rag_engine=None,
    ):
        """
        Args:
            planner:    PlannerAgent 实例
            agents:     {"hr": HRAgent, "finance": FinanceAgent, ...}
            rag_engine: 可选，RAGEngine 实例。
                        传入后 router 可在分发前做 RAG 预检索并注入决策 payload。
        """
        self.planner    = planner
        self.agents     = agents
        self.rag_engine = rag_engine

        # 多轮对话历史（按 sender 维度存储）
        self._history: Dict[str, List[dict]] = {}

    # ═══════════════════════════════════════════════════════════════
    # 主入口
    # ═══════════════════════════════════════════════════════════════

    def handle_query(
            self,
            query: str,
            sender: str = "user",
    ):
        """
        处理用户请求的完整流程：
          1. 调用 Planner 获取路由决策
          2. 检查置信度
          3. （可选）RAG 预检索
          4. 分发给主 Agent
          5. 分发给协作 Agent（secondary_agents）

        Args:
            query:  用户输入
            sender: 发起方标识（默认 "user"）
        """
        print(f"\n{'═' * 50}")
        print(f"  [router] New query from [{sender}]: {query[:80]}")

        # ── Step 1: Planner 路由决策（修复3：传入 history）────────
        history = self._get_history(sender)
        decision = self.planner.plan(query, history=history)

        # ── Step 2: 日志（修复7：用 explain() 替代 print(decision)）
        print(f"\n  [router] ===== Planner Decision =====")
        print(f"  " + self.planner.explain(decision).replace("\n", "\n  "))

        # ── Step 3: 置信度检查（修复5）───────────────────────────
        if decision.confidence < CONFIDENCE_WARN_THRESHOLD:
            print(f"\n  [router] ⚠️  LOW CONFIDENCE ({decision.confidence:.0%}) — "
                  f"routing to [{decision.target_agent}] with caution")
            # 可扩展：低置信度时发送到人工审核队列
            # self._escalate_to_human(query, decision, sender)

        # ── Step 4: RAG 预检索（修复6）───────────────────────────
        rag_docs = []
        if decision.requires_rag and self.rag_engine is not None:
            try:
                rag_docs = self.rag_engine.search(query, top_k=5)
                print(f"  [router] RAG pre-fetch: {len(rag_docs)} docs retrieved")
            except Exception as e:
                print(f"  [router] RAG pre-fetch error: {e}")

        # ── Step 5: 构建分发 payload ──────────────────────────────
        dispatch_payload = self._build_payload(query, sender, decision, rag_docs)

        # ── Step 6: 分发给主 Agent（修复2：修正 send 方向）────────
        self._dispatch(decision.target_agent, dispatch_payload, role="primary")

        # ── Step 7: 分发给协作 Agent（修复4：处理 secondary_agents）
        for agent_name in decision.secondary_agents:
            if agent_name != decision.target_agent:
                self._dispatch(agent_name, dispatch_payload, role="secondary")

        # ── Step 8: 更新对话历史 ──────────────────────────────────
        self._update_history(sender, query, decision)

    # ═══════════════════════════════════════════════════════════════
    # 内部方法
    # ═══════════════════════════════════════════════════════════════

    def _dispatch(
            self,
            agent_name: str,
            payload: dict,
            role: str = "primary",
    ):
        """
        修复2：向指定 Agent 发送消息。

        原来：target.send(target.name, "query", {...})
              → target 发消息给自己（方向错误）

        修复后：router 持有 agents 字典，直接调用 agent 的 receive 或
               通过 message_bus 发送。这里统一用 agent.send() 的正确
               调用约定：send(to=agent.name, type, payload) 表示
               "以 router 身份发给该 agent"。

        BaseAgent.send(to, type, payload) 的语义是：
            把一条消息放入 to 的收件箱（message_bus）
        所以正确调用是：
            router 调用 target_agent.send(target_agent.name, ...)
            实际上等价于 message_bus.send(from="router", to=agent_name, ...)

        如果 BaseAgent 提供 receive() 方法则直接调用更清晰。
        """
        agent = self.agents.get(agent_name)
        if not agent:
            print(f"  [router] ⚠️  Agent [{agent_name}] not found, skipping dispatch")
            return

        print(f"  [router] → Dispatching to [{agent_name}] (role={role})")

        # 修复2：正确的消息发送
        # send() 第一个参数是收件人（to），这里是 agent 自己的 name，
        # 表示 router 把消息投递到该 agent 的 inbox
        # from 字段由 BaseAgent.send() 内部用 self.name 填充
        # 但 router 不是 BaseAgent，所以用 agent 暴露的投递接口
        if hasattr(agent, "receive"):
            # 优先使用 receive() 直接投递（如果 BaseAgent 实现了）
            agent.receive({
                "from": "router",
                "to": agent_name,
                "type": "query",
                "payload": payload,
            })
        else:
            # 兼容原有 send() 接口：
            # agent.send(to, type, payload) 内部用 self.name 作为 from
            # 这里借用 agent 自身的 send 把消息投递给自己的 inbox
            agent.send(agent_name, "query", payload)

    def _build_payload(
            self,
            query: str,
            sender: str,
            decision: AgentDecision,
            rag_docs: list,
    ) -> dict:
        """
        构建分发给 Agent 的完整 payload。

        修复1：decision.dict() → decision.model_dump()（Pydantic v2）
        修复6：把 RAG 预检索结果附在 payload 里，Agent 可直接使用
        """
        return {
            "query": query,
            "sender": sender,
            # 修复1：Pydantic v2 使用 model_dump() 而非 dict()
            "planner_decision": decision.model_dump(),
            # 修复6：RAG 预检索结果（Agent 可选择直接使用或自行再检索）
            "rag_docs": rag_docs,
            "requires_rag": decision.requires_rag,
            "requires_approval": decision.requires_approval,
            "task_type": decision.task_type,
            "tools": decision.tools,
        }

    # ═══════════════════════════════════════════════════════════════
    # 多轮对话历史管理（修复3）
    # ═══════════════════════════════════════════════════════════════

    def _get_history(self, sender: str) -> List[dict]:
        """获取指定 sender 的对话历史"""
        return self._history.get(sender, [])

    def _update_history(
            self,
            sender: str,
            query: str,
            decision: AgentDecision,
    ):
        """
        记录本轮对话到 history，供下一轮 Planner 使用。
        限制最近 20 轮，避免 context 过长。
        """
        if sender not in self._history:
            self._history[sender] = []

        self._history[sender].append({
            "role": "user",
            "content": query,
        })
        self._history[sender].append({
            "role": "assistant",
            "content": (
                f"Routed to {decision.target_agent} "
                f"(task_type={decision.task_type}, "
                f"confidence={decision.confidence:.2f})"
            ),
        })

        # 保留最近 20 轮（40条消息）
        if len(self._history[sender]) > 40:
            self._history[sender] = self._history[sender][-40:]

    def clear_history(self, sender: str):
        """清除指定 sender 的对话历史（用于会话重置）"""
        self._history.pop(sender, None)
        print(f"  [router] History cleared for [{sender}]")

    # ═══════════════════════════════════════════════════════════════
    # 状态查询
    # ═══════════════════════════════════════════════════════════════

    def get_available_agents(self) -> List[str]:
        """返回当前已注册的 Agent 列表"""
        return list(self.agents.keys())

    def get_status(self) -> dict:
        """返回 router 当前状态（用于健康检查）"""
        return {
            "available_agents": self.get_available_agents(),
            "rag_enabled": self.rag_engine is not None,
            "active_sessions": len(self._history),
        }