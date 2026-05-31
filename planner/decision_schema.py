# planner/decision_schema.py
"""
AgentDecision Schema  v2.0
===========================
修复内容：
  1. target_agent 加枚举验证，防止 LLM 填写不存在的 Agent 名
  2. task_type 改为 Literal 枚举，限制合法值
  3. tools 字段加枚举验证，防止 LLM 填写不存在的工具名
  4. 新增 secondary_agents：支持多 Agent 协作场景
  5. 新增 confidence：LLM 对决策的置信度，供 orchestrator 决策参考
  6. 新增 from_dict()：带容错的工厂方法，供 planner_agent 使用
"""

from pydantic import BaseModel, field_validator
from typing import List, Optional, Literal


# 系统中合法的 Agent 名称
VALID_AGENTS = {"hr", "finance", "policy", "navigation", "planner", "orchestrator"}

# 系统中合法的工具名称
VALID_TOOLS = {"policy", "map", "rag"}

# 合法的任务类型
VALID_TASK_TYPES = {"query", "approval", "task", "workflow", "background"}


class AgentDecision(BaseModel):

    # ── 核心路由字段 ──────────────────────────────────────────
    target_agent: str
    """主要处理此请求的 Agent"""

    secondary_agents: List[str] = []
    """需要协作的次要 Agent（复杂多步骤任务时使用）"""

    # ── 能力标记 ─────────────────────────────────────────────
    requires_rag: bool = False
    """是否需要 RAG 知识库检索"""

    requires_approval: bool = False
    """是否需要走审批流程"""

    tools: List[str] = []
    """需要调用的外部工具列表"""

    # ── 任务元数据 ────────────────────────────────────────────
    task_type: Literal["query", "approval", "task", "workflow", "background"] = "query"
    """任务类型"""

    reason: str = ""
    """Planner 的决策理由（用于审计和调试）"""

    confidence: float = 1.0
    """决策置信度 0.0~1.0，低置信度时 orchestrator 可触发人工确认"""

    # ═══════════════════════════════════════════════════════════════
    # 字段验证
    # ═══════════════════════════════════════════════════════════════

    @field_validator("target_agent")
    @classmethod
    def validate_target_agent(cls, v: str) -> str:
        """修复1：限制 target_agent 只能是系统中存在的 Agent"""
        v = v.lower().strip()
        if v not in VALID_AGENTS:
            raise ValueError(
                f"Invalid target_agent '{v}'. Must be one of: {sorted(VALID_AGENTS)}"
            )
        return v

    @field_validator("secondary_agents")
    @classmethod
    def validate_secondary_agents(cls, v: List[str]) -> List[str]:
        """修复4：验证所有协作 Agent 名称合法"""
        result = []
        for agent in v:
            a = agent.lower().strip()
            if a in VALID_AGENTS:
                result.append(a)
            # 非法 Agent 名静默过滤，不崩溃
        return result

    @field_validator("tools")
    @classmethod
    def validate_tools(cls, v: List[str]) -> List[str]:
        """修复3：过滤掉不存在的工具名"""
        result = []
        for tool in v:
            t = tool.lower().strip()
            if t in VALID_TOOLS:
                result.append(t)
            # 非法工具名静默过滤
        return result

    @field_validator("confidence")
    @classmethod
    def validate_confidence(cls, v: float) -> float:
        """修复5：置信度限制在 0.0~1.0"""
        return max(0.0, min(1.0, v))

    # ═══════════════════════════════════════════════════════════════
    # 工厂方法
    # ═══════════════════════════════════════════════════════════════

    @classmethod
    def from_dict(cls, data: dict, fallback_agent: str = "policy") -> "AgentDecision":
        """
        修复6：带完整容错的工厂方法，供 planner_agent 使用。

        处理 LLM 可能返回的问题：
          - target_agent 是不合法的 Agent 名 → 使用 fallback_agent
          - tools 包含不存在的工具 → 过滤掉
          - confidence 超出范围 → 自动 clamp
          - 缺少必填字段 → 使用默认值

        Args:
            data:           从 LLM 响应解析出的 dict
            fallback_agent: 当 target_agent 无效时的兜底 Agent

        Returns:
            合法的 AgentDecision 实例
        """
        # 预处理：target_agent 如果不合法则替换为 fallback
        raw_agent = str(data.get("target_agent", "")).lower().strip()
        if raw_agent not in VALID_AGENTS:
            print(f"  [planner] WARNING: Invalid target_agent '{raw_agent}', "
                  f"falling back to '{fallback_agent}'")
            data = {**data, "target_agent": fallback_agent}

        try:
            return cls(**data)
        except Exception as e:
            print(f"  [planner] Schema validation error: {e}, using safe fallback")
            return cls(
                target_agent=fallback_agent,
                requires_rag=True,
                task_type="query",
                reason=f"fallback due to schema error: {e}",
                confidence=0.3,
            )

    def is_multi_agent(self) -> bool:
        """是否需要多 Agent 协作"""
        return len(self.secondary_agents) > 0

    def needs_tool(self, tool_name: str) -> bool:
        """检查是否需要某个特定工具"""
        return tool_name in self.tools