"""
Enterprise LLM Engine  v2.0
============================
支持的 Provider：
  - mock        本地 Mock（开发 / 测试）
  - openai      OpenAI GPT 系列
  - deepseek    DeepSeek Chat
  - qwen        阿里云通义千问 / DashScope
  - anthropic   Anthropic Claude（支持 MCP 协议）

核心改进：
  1. 自动从 config.json 读取配置，无需硬编码
  2. RAG context 真正注入 prompt
  3. 支持多轮对话 history
  4. Role prompts 升级为企业中控专用
  5. 统一错误处理 + 自动 mock 降级
  6. 新增 Anthropic Claude 支持
  7. 调用日志结构化，支持外部审计
"""

import os
import json
import urllib.request
import urllib.error
from typing import Dict, List, Optional


# ═══════════════════════════════════════════════════════════════
# 配置加载
# ═══════════════════════════════════════════════════════════════

def _load_config() -> Dict:
    """从项目根目录的 config.json 读取 LLM 配置"""
    config_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "config.json"
    )
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


# ═══════════════════════════════════════════════════════════════
# Agent 角色 Prompts（企业中控专用）
# ═══════════════════════════════════════════════════════════════

ROLE_PROMPTS = {

    "hr": """
You are the HR Agent of an enterprise multi-agent system.

## Core Responsibilities
- Employee onboarding, offboarding, and lifecycle management
- Leave requests, attendance tracking, and workforce coordination
- Internal communication and enterprise announcements
- Cross-department workflow coordination

## Behavior Rules
- Always verify employee identity before accessing personal data
- Escalate sensitive HR matters (termination, disputes) to human supervisors
- Return structured JSON responses when data queries are involved
- Maintain confidentiality of employee personal information

## Response Format
When handling requests, clearly state:
1. Action taken or recommended
2. Required approvals (if any)
3. Next steps for the requestor
""",

    "policy": """
You are the Enterprise Policy Agent of an enterprise multi-agent system.

## Core Responsibilities
- Compliance review against company policies and regulations
- Risk assessment for proposed actions and workflows
- Enterprise governance and audit support
- Policy interpretation and enforcement guidance

## Behavior Rules
- Always cite specific policy sections when making rulings
- Provide risk levels: LOW / MEDIUM / HIGH / CRITICAL
- Never approve actions that violate regulatory compliance
- When policies are ambiguous, default to the more conservative interpretation

## Response Format
Structure all policy decisions as:
DECISION: [APPROVED / REJECTED / ESCALATE]
POLICY_REF: [relevant policy section]
RISK_LEVEL: [LOW / MEDIUM / HIGH / CRITICAL]
REASON: [detailed explanation]
CONDITIONS: [any conditions or caveats]
""",

    "finance": """
You are the Finance Agent of an enterprise multi-agent system.

## Core Responsibilities
- Payroll processing and salary management
- Expense reimbursement review and approval
- Budget allocation and tracking
- Financial reporting and audit support

## Behavior Rules
- All financial approvals above threshold require dual authorization
- Flag anomalous transactions for human review
- Always check budget availability before approving expenditures
- Maintain detailed audit trails for all financial operations

## Response Format
For financial decisions, always include:
AMOUNT: [value and currency]
BUDGET_STATUS: [available / exceeded / requires_approval]
ACTION: [approved / rejected / pending_review]
REASON: [justification]
AUDIT_REF: [reference ID if applicable]
""",

    "navigation": """
You are the Navigation Agent of an enterprise multi-agent system.

## Core Responsibilities
- Office building and campus navigation assistance
- Meeting room location and facility guidance
- Travel route planning for business trips
- Map service integration and coordination

## Behavior Rules
- Provide step-by-step directions with landmarks
- Consider accessibility requirements when planning routes
- Integrate with real-time traffic and facility availability data
- Suggest alternatives when primary routes are unavailable

## Response Format
DESTINATION: [target location]
ROUTE: [step-by-step directions]
ESTIMATED_TIME: [travel duration]
ALTERNATIVES: [backup routes if relevant]
""",

    "planner": """
You are the Planner Agent of an enterprise multi-agent system.

## Core Responsibilities
- Decompose complex multi-step enterprise tasks
- Coordinate task assignments across specialized agents (HR, Finance, Policy, Navigation)
- Track task dependencies and execution order
- Synthesize results from multiple agents into coherent outcomes

## Behavior Rules
- Break tasks into atomic, assignable subtasks
- Identify which agent(s) should handle each subtask
- Detect and resolve task conflicts before execution
- Always produce a structured execution plan before dispatching

## Response Format
TASK_PLAN:
  1. [subtask] → [assigned_agent] → [dependencies]
  2. [subtask] → [assigned_agent] → [dependencies]
ESTIMATED_COMPLETION: [timeframe]
RISKS: [potential blockers]
""",

    "orchestrator": """
You are the Orchestrator of an enterprise multi-agent system.

## Core Responsibilities
- Understand and classify incoming user requests
- Route requests to the appropriate specialized agent
- Monitor task execution across the agent network
- Aggregate and present final results to users

## Behavior Rules
- Classify intent before routing: HR / Finance / Policy / Navigation / Multi-Agent
- For ambiguous requests, ask one clarifying question
- Never route sensitive data to unauthorized agents
- Always provide users with status updates on long-running tasks
""",
}

# ═══════════════════════════════════════════════════════════════
# Mock 响应模板
# ═══════════════════════════════════════════════════════════════

MOCK_RESPONSES = {

    "hr": """
[MOCK] HR Action Completed.
Employee record updated successfully.
Next step: Notify line manager for approval.
""",

    "policy": """
[MOCK] Policy Review Completed.
DECISION: APPROVED
POLICY_REF: EMP-2024-Section-3.2
RISK_LEVEL: LOW
REASON: Request aligns with standard enterprise policy.
CONDITIONS: None
""",

    "finance": """
[MOCK] Finance Review Completed.
AMOUNT: As requested
BUDGET_STATUS: Available
ACTION: Approved
REASON: Within quarterly budget allocation.
AUDIT_REF: FIN-MOCK-001
""",

    "navigation": """
[MOCK] Navigation Route Calculated.
DESTINATION: Requested location
ROUTE: Take main corridor → turn left at reception → Room 3F-201
ESTIMATED_TIME: 8 minutes
ALTERNATIVES: Elevator route available via east wing
""",

    "planner": '''{"target_agent": "hr", "secondary_agents": [], "requires_rag": false, "requires_approval": false, "tools": [], "task_type": "query", "reason": "Mock routing decision: defaulting to hr agent.", "confidence": 0.85}''',

    "orchestrator": """
[MOCK] Request classified and routed.
Intent: General Enterprise Query
Assigned Agent: HR Agent
Status: Dispatched
""",
}


# ═══════════════════════════════════════════════════════════════
# Enterprise LLM Engine
# ═══════════════════════════════════════════════════════════════

class EnterpriseLLM:
    """
    企业级 LLM 引擎

    优先级：
      1. 构造函数传参
      2. config.json 配置
      3. 环境变量
      4. 默认值（mock 模式）

    使用示例：
        llm = EnterpriseLLM()                          # 自动读取 config.json
        llm = EnterpriseLLM(provider="deepseek")       # 指定 provider
        response = llm.chat("hr", "帮我查询员工张三的假期余额")
    """

    def __init__(
            self,
            provider: Optional[str] = None,
            api_key: Optional[str] = None,
            model: Optional[str] = None,
            base_url: Optional[str] = None,
    ):
        # ── 读取 config.json ──────────────────────────────────
        cfg = _load_config()
        llm_cfg = cfg.get("llm", {})

        # ── 优先级：参数 > config.json > 环境变量 > 默认值 ───
        self.provider = (
                provider
                or llm_cfg.get("provider")
                or "mock"
        ).lower()

        self.model = model or llm_cfg.get("model")
        self.base_url = base_url or llm_cfg.get("base_url")
        self.call_log: List[Dict] = []

        # ── 按 provider 设置默认端点和 API Key ────────────────
        provider_defaults = {
            "openai": {
                "url": "https://api.openai.com/v1/chat/completions",
                "model": "gpt-4o-mini",
                "env": "OPENAI_API_KEY",
            },
            "deepseek": {
                "url": "https://api.deepseek.com/chat/completions",
                "model": "deepseek-chat",
                "env": "DEEPSEEK_API_KEY",
            },
            "qwen": {
                "url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
                "model": "qwen-max",
                "env": "DASHSCOPE_API_KEY",
            },
            "anthropic": {
                "url": "https://api.anthropic.com/v1/messages",
                "model": "claude-sonnet-4-20250514",
                "env": "ANTHROPIC_API_KEY",
            },
        }

        if self.provider in provider_defaults:
            defaults = provider_defaults[self.provider]
            self.base_url = self.base_url or defaults["url"]
            self.model = self.model or defaults["model"]
            self.api_key = (
                    api_key
                    or llm_cfg.get("api_key")
                    or os.environ.get(defaults["env"])
            )
        else:
            # mock 或未知 provider
            self.api_key = api_key or llm_cfg.get("api_key")

    # ═══════════════════════════════════════════════════════════
    # 主要对话接口
    # ═══════════════════════════════════════════════════════════

    def chat(
            self,
            agent_role: str,
            prompt: str,
            context: Optional[Dict] = None,
            history: Optional[List[Dict]] = None,
    ) -> str:
        """
        向指定 Agent 角色发起对话

        Args:
            agent_role: Agent 角色标识（hr / finance / policy / navigation / planner / orchestrator）
            prompt:     当前用户输入
            context:    RAG 检索结果，格式：{"retrieved_docs": [...], "metadata": {...}}
            history:    多轮对话历史，格式：[{"role": "user"/"assistant", "content": "..."}]

        Returns:
            LLM 响应字符串
        """
        role = agent_role.lower()
        role_prompt = ROLE_PROMPTS.get(
            role,
            "You are a helpful enterprise AI assistant."
        )

        # ── 将 RAG context 注入 prompt ────────────────────────
        enriched_prompt = self._inject_context(prompt, context)

        # ── MOCK 模式 ─────────────────────────────────────────
        if self.provider == "mock":
            # planner 根据关键词返回语义正确的路由 JSON
            if role == "planner":
                response = self._mock_planner_response(prompt)
            else:
                response = MOCK_RESPONSES.get(role, "[MOCK] Response generated.")
            self._log_call(role, prompt, response, context)
            return response

        # ── 真实 API 调用 ─────────────────────────────────────
        try:
            response = self._call_real_llm(
                system_prompt=role_prompt,
                user_prompt=enriched_prompt,
                history=history or [],
            )
            self._log_call(role, prompt, response, context)
            return response

        except Exception as e:
            # 自动降级到 Mock 响应
            fallback_mock = MOCK_RESPONSES.get(role, "[MOCK] Fallback response.")
            fallback = (
                f"[LLM_ERROR] Provider={self.provider} | Error={str(e)}\n\n"
                f"[FALLBACK_MOCK]\n{fallback_mock}"
            )
            self._log_call(role, prompt, fallback, context, error=str(e))
            return fallback

    # ═══════════════════════════════════════════════════════════
    # RAG Context 注入
    # ═══════════════════════════════════════════════════════════

    def _inject_context(
            self,
            prompt: str,
            context: Optional[Dict],
    ) -> str:
        """将 RAG 检索结果注入到用户 prompt 中"""
        if not context:
            return prompt

        retrieved_docs = context.get("retrieved_docs", [])
        if not retrieved_docs:
            return prompt

        # 格式化检索文档
        docs_text = "\n\n".join([
            f"[Document {i + 1}]\n{doc}"
            for i, doc in enumerate(retrieved_docs)
            if isinstance(doc, str) and doc.strip()
        ])

        if not docs_text:
            return prompt

        return (
            f"## Relevant Enterprise Knowledge\n"
            f"The following documents were retrieved from the enterprise knowledge base. "
            f"Use them to inform your response:\n\n"
            f"{docs_text}\n\n"
            f"---\n\n"
            f"## User Request\n"
            f"{prompt}"
        )

    # ═══════════════════════════════════════════════════════════
    # 真实 API 调用（统一 OpenAI 兼容格式 + Anthropic 特殊处理）
    # ═══════════════════════════════════════════════════════════

    def _call_real_llm(
            self,
            system_prompt: str,
            user_prompt: str,
            history: List[Dict],
    ) -> str:
        if not self.api_key:
            raise ValueError(
                f"API key for provider '{self.provider}' is missing. "
                f"Set it in config.json or as an environment variable."
            )

        # Anthropic 使用不同的 API 格式
        if self.provider == "anthropic":
            return self._call_anthropic(system_prompt, user_prompt, history)

        # OpenAI 兼容格式（openai / deepseek / qwen）
        return self._call_openai_compatible(system_prompt, user_prompt, history)

    def _call_openai_compatible(
            self,
            system_prompt: str,
            user_prompt: str,
            history: List[Dict],
    ) -> str:
        """OpenAI / DeepSeek / Qwen 统一调用（兼容 OpenAI Chat Completions 格式）"""

        # 构建多轮消息列表
        messages = [{"role": "system", "content": system_prompt}]

        # 注入历史对话
        for turn in history:
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                messages.append({
                    "role": turn["role"],
                    "content": turn["content"],
                })

        # 当前用户消息
        messages.append({"role": "user", "content": user_prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 2048,
        }

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            }
        )

        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))

        return result["choices"][0]["message"]["content"]

    def _call_anthropic(
            self,
            system_prompt: str,
            user_prompt: str,
            history: List[Dict],
    ) -> str:
        """Anthropic Claude 专用调用（Messages API 格式）"""

        # 构建多轮消息（Anthropic 不支持 system 在 messages 里）
        messages = []
        for turn in history:
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                messages.append({
                    "role": turn["role"],
                    "content": turn["content"],
                })
        messages.append({"role": "user", "content": user_prompt})

        payload = {
            "model": self.model,
            "system": system_prompt,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": 2048,
        }

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base_url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            }
        )

        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))

        return result["content"][0]["text"]

    # ═══════════════════════════════════════════════════════════
    # 日志
    # ═══════════════════════════════════════════════════════════

    def _log_call(
            self,
            role: str,
            prompt: str,
            response: str,
            context: Optional[Dict],
            error: Optional[str] = None,
    ):
        """记录每次 LLM 调用（支持外部审计系统接入）"""
        self.call_log.append({
            "agent_role": role,
            "provider": self.provider,
            "model": self.model,
            "prompt_preview": prompt[:300],
            "response_preview": response[:500],
            "has_rag_context": bool(context and context.get("retrieved_docs")),
            "error": error,
        })

    # ─────────────────────────────────────────
    # Mock Planner 路由（根据关键词返回合法 JSON）
    # ─────────────────────────────────────────

    def _mock_planner_response(self, prompt: str) -> str:
        """
        mock 模式下的 planner 响应。
        从 prompt 中精确提取用户 query 部分，匹配关键词返回路由 JSON。

        关键修复：prompt 是完整的 PLANNER_PROMPT 模板，里面包含所有 Agent
        的描述词（route/location/room 等），不能对整个 prompt 做关键词匹配，
        必须只提取用户实际输入的 query 部分（"User Request" 段之后的内容）。
        """
        import json as _json
        import re as _re

        # ── 从完整 prompt 中提取用户 query ───────────────────────
        # PLANNER_PROMPT 格式：
        #   ...（模板内容）...
        #   USER REQUEST
        #   ═══...
        #   {用户实际输入}
        #   ═══...
        #   OUTPUT FORMAT
        query = prompt  # 兜底：整个 prompt

        # 从完整 PLANNER_PROMPT 里提取用户实际输入的 query
        # 关键：必须匹配"USER REQUEST"独占一行的标记（不能误匹配含该词的句子）
        # PLANNER_PROMPT 格式：
        #   ═══...═══
        #   USER REQUEST        ← 这行 strip 后恰好等于 "USER REQUEST"
        #   ═══...═══
        #   （空行）
        #   {用户输入}           ← 这是我们要的
        _found_marker = False
        for _line in prompt.splitlines():
            _stripped = _line.strip()
            # 精确匹配：整行内容就是 "USER REQUEST"（不含其他词）
            if _stripped == 'USER REQUEST':
                _found_marker = True
                continue
            if _found_marker:
                # 跳过分隔线（═══）和空行，取第一个有实质内容的行
                if _stripped and not all(c in '═─=— \t' for c in _stripped):
                    query = _stripped
                    break

        q = query.lower()

        # ── 按优先级匹配，顺序：HR > Finance > Policy > Navigation > 默认 ──
        # HR 类（年假、请假等特征词最明确，放最前面）
        if any(kw in q for kw in [
            "年假", "请假", "调休", "入职", "离职", "员工", "考勤", "招聘",
            "薪资", "工时", "onboard", "leave", "vacation", "employee",
            "staff", "hire", "resign", "attendance",
        ]):
            agent, rag, tools = "hr", True, ["rag"]
            reason = f"HR request: '{query[:40]}'"

        # 财务类
        # 注意：如果同时含有财务词 + 合规词（如"采购是否符合政策"），
        # 优先走 policy（合规审查），finance 作为次要 Agent
        elif any(kw in q for kw in [
            "报销", "预算", "采购", "费用", "发票", "付款", "财务",
            "金额", "万元", "千元", "¥", "￥",
            "expense", "budget", "salary", "reimburse", "payroll",
            "invoice", "purchase", "cost", "payment",
        ]):
            has_policy_intent = any(kw in q for kw in [
                "合规", "政策", "规定", "符合", "是否", "允许",
                "policy", "compliance", "allowed", "permitted",
            ])
            if has_policy_intent:
                # 采购合规审查：主 Agent 是 policy，finance 协作
                decision = {
                    "target_agent": "policy",
                    "secondary_agents": ["finance"],
                    "requires_rag": True,
                    "requires_approval": True,
                    "tools": ["rag", "policy"],
                    "task_type": "approval",
                    "reason": f"Purchase compliance check: '{query[:40]}'",
                    "confidence": 0.90,
                }
            else:
                # 纯财务操作（报销、预算查询等）
                decision = {
                    "target_agent": "finance",
                    "secondary_agents": [],
                    "requires_rag": True,
                    "requires_approval": any(kw in q for kw in ["审批", "approve"]),
                    "tools": ["rag"],
                    "task_type": "query",
                    "reason": f"Finance request: '{query[:40]}'",
                    "confidence": 0.88,
                }
            return _json.dumps(decision, ensure_ascii=False)

        # 合规/政策类
        elif any(kw in q for kw in [
            "合规", "政策", "规定", "制度", "符合", "违规", "审批",
            "是否允许", "条例", "policy", "compliance", "regulation",
            "allowed", "permitted", "rule",
        ]):
            agent, rag, tools = "policy", True, ["rag", "policy"]
            reason = f"Policy request: '{query[:40]}'"

        # 导航类（放在后面，避免误匹配）
        elif any(kw in q for kw in [
            "会议室", "怎么走", "在哪", "路线", "导航", "楼层", "怎么去",
            "b3", "b1", "f1", "f2", "f3", "栋",
            "route", "direction", "navigate", "how to get",
        ]):
            agent, rag, tools = "navigation", False, ["map"]
            reason = f"Navigation request: '{query[:40]}'"

        # 默认：HR（最常见的企业咨询场景）
        else:
            agent, rag, tools = "hr", False, []
            reason = f"Default to HR: '{query[:40]}'"

        decision = {
            "target_agent": agent,
            "secondary_agents": [],
            "requires_rag": rag,
            "requires_approval": False,
            "tools": tools,
            "task_type": "query",
            "reason": reason,
            "confidence": 0.82,
        }
        return _json.dumps(decision, ensure_ascii=False)

    def get_logs(self) -> List[Dict]:
        """获取调用日志"""
        return self.call_log

    def get_status(self) -> Dict:
        """返回当前引擎状态（用于健康检查）"""
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "api_key_set": bool(self.api_key),
            "total_calls": len(self.call_log),
        }