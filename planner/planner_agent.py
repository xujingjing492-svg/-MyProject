# planner/planner_agent.py
"""
PlannerAgent  v2.0
===================
修复内容：
  1. llm.chat() 使用关键字参数，对齐 llm.py v2 接口（context=None 而非 {}）
  2. JSON 解析加 markdown 代码块剥离，防止 LLM 返回 ```json ... ``` 导致崩溃
  3. fallback 决策根据 query 关键词智能推断，不再硬编码 "policy"
  4. 新增多轮 history 支持
  5. 新增 PLANNER_SYSTEM_PROMPT 分离，传入 llm 的 system 层（通过 context）
  6. AgentDecision 创建改用 from_dict() 带容错工厂方法
  7. 新增 explain() 方法：返回人类可读的决策摘要，用于日志和调试
"""

import json
import re
from typing import Optional, List

from planner.prompt_templates import PLANNER_PROMPT, PLANNER_SYSTEM_PROMPT
from planner.decision_schema import AgentDecision, VALID_AGENTS


class PlannerAgent:

    def __init__(self, llm):
        self.llm = llm

    # ═══════════════════════════════════════════════════════════════
    # 核心规划接口
    # ═══════════════════════════════════════════════════════════════

    def plan(
            self,
            query: str,
            history: Optional[List[dict]] = None,
    ) -> AgentDecision:
        """
        分析用户请求，返回结构化路由决策。

        Args:
            query:   用户当前输入
            history: 多轮对话历史（修复4），格式：
                     [{"role": "user"/"assistant", "content": "..."}]

        Returns:
            AgentDecision 实例
        """
        prompt = PLANNER_PROMPT.format(query=query)

        # 修复1：使用关键字参数，context=None（不传空 {}）
        # 修复5：system prompt 通过 retrieved_docs 注入到 llm context
        #        （llm.py 会将其拼入 prompt 开头，相当于 system 层补充）
        response = self.llm.chat(
            agent_role="planner",
            prompt=prompt,
            context={
                "retrieved_docs": [PLANNER_SYSTEM_PROMPT],
                "metadata": {"source": "planner_system_prompt"},
            },
            history=history or [],
        )

        return self._parse_response(response, query)

    # ═══════════════════════════════════════════════════════════════
    # 响应解析
    # ═══════════════════════════════════════════════════════════════

    def _parse_response(self, response: str, query: str) -> AgentDecision:
        """
        从 LLM 响应中解析 AgentDecision。

        修复2：LLM 经常返回 markdown 代码块包裹的 JSON，原来直接 json.loads 会崩溃。
        修复3：解析失败时根据 query 关键词智能推断，不再硬编码 "policy"。
        修复6：使用 AgentDecision.from_dict() 带验证的工厂方法。
        """
        # ── Step 1: 剥离 markdown 代码块 ─────────────────────────
        cleaned = self._strip_markdown(response)

        # ── Step 2: 尝试解析 JSON ─────────────────────────────────
        try:
            data = json.loads(cleaned)
            if not isinstance(data, dict):
                raise ValueError(f"Expected dict, got {type(data)}")

            decision = AgentDecision.from_dict(data)
            print(f"  [planner] Decision: {decision.target_agent} "
                  f"(confidence={decision.confidence:.2f})")
            return decision

        except (json.JSONDecodeError, ValueError) as e:
            print(f"  [planner] JSON parse error: {e}")
            print(f"  [planner] Raw response: {response[:200]}")
            return self._fallback_decision(query, reason=str(e))

    def _strip_markdown(self, text: str) -> str:
        """
        修复2：剥离 LLM 可能返回的 markdown 代码块包裹。

        处理以下格式：
          ```json\n{...}\n```
          ```\n{...}\n```
          {直接的 JSON}
        """
        text = text.strip()

        # 匹配 ```json ... ``` 或 ``` ... ```
        pattern = r"```(?:json)?\s*([\s\S]*?)\s*```"
        match = re.search(pattern, text)
        if match:
            return match.group(1).strip()

        # 尝试直接找 JSON 对象（第一个 { 到最后一个 }）
        start = text.find("{")
        end   = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return text[start:end + 1]

        return text

    def _fallback_decision(self, query: str, reason: str = "") -> AgentDecision:
        """
        修复3：根据 query 关键词推断兜底 Agent，不再硬编码 "policy"。

        原来：fallback 永远是 policy + requires_rag=True
        现在：按关键词优先级推断，推断不出才真正兜底到 policy
        """
        q = query.lower()

        # 按关键词推断 target_agent
        # 注意：检查顺序很重要，navigation 在 finance/policy 之前避免误路由
        agent_keywords = {
            "hr": [
                # 英文
                "employee", "staff", "onboard", "leave", "vacation",
                "hire", "resign", "attendance", "hr", "annual leave", "day off",
                # 中文
                "人事", "员工", "假期", "年假", "请假", "入职", "离职",
                "考勤", "招聘", "薪资", "工时", "调休",
            ],
            "finance": [
                # 英文
                "expense", "reimburse", "budget", "salary", "payroll",
                "invoice", "purchase", "cost", "payment", "finance",
                # 中文（注意：不用"元"避免误匹配，用更精确的财务词）
                "报销", "预算", "工资", "采购", "费用", "发票",
                "付款", "财务", "金额", "万元", "千元", "百元",
                "¥", "￥", "预算", "账单", "审批金额",
            ],
            "navigation": [
                # 英文
                "where", "route", "direction", "location", "map",
                "office", "room", "floor", "navigate", "how to get",
                # 中文（导航词优先级高，需要在 policy/finance 之前匹配）
                "路线", "位置", "导航", "怎么走", "在哪", "地址",
                "会议室", "楼层", "园区", "出口", "怎么去", "如何到达",
                "b栋", "a栋", "c栋", "f1", "f2", "f3", "b3", "b1",
            ],
            "policy": [
                # 英文
                "policy", "comply", "compliance", "regulation", "approve",
                "allowed", "permitted", "rule", "guideline",
                # 中文
                "合规", "政策", "规定", "制度", "是否允许",
                "符合", "违规", "条例",
            ],
        }

        for agent, keywords in agent_keywords.items():
            if any(kw in q for kw in keywords):
                print(f"  [planner] Fallback: keyword match → {agent}")
                return AgentDecision(
                    target_agent=agent,
                    requires_rag=True,
                    task_type="query",
                    reason=f"keyword-based fallback (parse error: {reason})",
                    confidence=0.4,
                )

        # 完全无法推断 → 默认 policy（合规审查最安全）
        print(f"  [planner] Fallback: no keyword match → policy (safe default)")
        return AgentDecision(
            target_agent="policy",
            requires_rag=True,
            task_type="query",
            reason=f"safe fallback: unable to determine agent (parse error: {reason})",
            confidence=0.2,
        )

    # ═══════════════════════════════════════════════════════════════
    # 工具方法
    # ═══════════════════════════════════════════════════════════════

    def explain(self, decision: AgentDecision) -> str:
        """
        修复7：返回人类可读的决策摘要，用于日志、调试和用户通知。

        示例输出：
            Routing to [finance] (+ policy)
            Task type : approval
            RAG needed: yes  |  Approval needed: yes
            Tools     : rag, policy
            Confidence: 87%
            Reason    : Purchase approval requires finance and policy review.
        """
        secondary = (
            f" (+ {', '.join(decision.secondary_agents)})"
            if decision.secondary_agents else ""
        )
        tools_str = ", ".join(decision.tools) if decision.tools else "none"

        lines = [
            f"Routing to [{decision.target_agent}]{secondary}",
            f"Task type : {decision.task_type}",
            f"RAG needed: {'yes' if decision.requires_rag else 'no'}"
            f"  |  Approval needed: {'yes' if decision.requires_approval else 'no'}",
            f"Tools     : {tools_str}",
            f"Confidence: {int(decision.confidence * 100)}%",
            f"Reason    : {decision.reason}",
        ]
        return "\n".join(lines)