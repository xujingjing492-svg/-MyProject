import os
from typing import Dict, Optional

# 原来的模板和角色
ROLE_PROMPTS = {
    "hr": "You are the HR agent handling onboarding, employee queries, and team coordination.",
    "policy": "You are the Policy agent responsible for compliance, approval reviews, and policy enforcement.",
    "navigation": "You are the Navigation agent handling routing, location services, and travel planning.",
    "finance": "You are the Finance agent managing budgets, expenses, and financial approvals.",
}

RESPONSE_TEMPLATES = {
    "hr": {
        "query": "HR analysis complete for: {query}. Recommendation: proceed with standard onboarding workflow.",
        "plan": "HR plan drafted: {plan}. Awaiting team approval.",
        "default": "HR agent acknowledges: {input}",
    },
    "policy": {
        "query": "Policy review: {query}. Status: compliant with current guidelines.",
        "approval_approved": "Policy agent APPROVES — {request_id}: {reason}",
        "approval_rejected": "Policy agent REJECTS — {request_id}: {reason}",
        "default": "Policy agent acknowledges: {input}",
    },
    "navigation": {
        "query": "Route calculated for: {query}. Estimated travel time: 25 min.",
        "default": "Navigation agent acknowledges: {input}",
    },
    "finance": {
        "query": "Financial analysis: {query}. Budget status: within limits.",
        "approval_approved": "Finance agent APPROVES — {request_id}: {reason}",
        "approval_rejected": "Finance agent REJECTS — {request_id}: {reason}",
        "default": "Finance agent acknowledges: {input}",
    },
}


class LLMMock:
    def __init__(self, llm_api_key: Optional[str] = None):
        """
        如果提供了 llm_api_key，会调用真实大模型返回回答。
        否则只使用本地模板模拟回答。
        """
        self.llm_api_key = llm_api_key or os.environ.get("LLM_API_KEY")
        self.call_log: list[Dict] = []

    def chat(self, agent_role: str, prompt: str, context: dict | None = None) -> str:
        role = agent_role.lower()
        templates = RESPONSE_TEMPLATES.get(role, RESPONSE_TEMPLATES.get("hr"))

        # 如果有真实 LLM API Key，就调用远程 LLM
        if self.llm_api_key:
            try:
                import openai  # 可以换成 Tavily SDK 或其他 LLM API
                openai.api_key = self.llm_api_key

                system_prompt = ROLE_PROMPTS.get(role, "You are a helpful agent.")

                response = openai.ChatCompletion.create(
                    model="qwen3.6-max-preview",  # 或者 "gpt-3.5-turbo"
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt}
                    ],
                    temperature=0.5,
                    max_tokens=300
                )

                answer = response.choices[0].message.content.strip()

                self.call_log.append({
                    "agent": role,
                    "prompt": prompt[:200],
                    "response": answer,
                    "context_layer": context.get("layer") if context else None
                })

                return answer

            except Exception as e:
                # 调用失败，回退到模板回答
                print(f"⚠️ LLM 调用失败，使用本地模板回答: {e}")

        # ── 本地模板回答 ──
        response = templates["default"].format(input=prompt[:100])
        for key in ("approval_approved", "approval_rejected", "plan", "query"):
            if key in prompt.lower() or key.split("_")[-1] in prompt.lower():
                response = templates[key].format(
                    query=prompt[:80], plan=prompt[:80],
                    request_id=context.get("request_id", "?") if context else "?",
                    reason="meets criteria" if "approved" in key else "does not meet criteria",
                    input=prompt[:80]
                )
                break

        self.call_log.append({
            "agent": role,
            "prompt": prompt[:200],
            "response": response,
            "context_layer": context.get("layer") if context else None
        })
        return response