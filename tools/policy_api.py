"""
PolicyAPI  v2.0
================
Real MCP Tool — Policy API with Tavily web search + local policy rules.

修复内容：
  1. 自动从 config.json 读取 Tavily 配置（api_key / timeout / web_search_enabled）
  2. 优先级：构造函数参数 > config.json > 环境变量 TAVILY_API_KEY
  3. web_search_enabled=false 时 smart_query() 不联网，避免意外流量
  4. Tavily 请求改为 POST（官方推荐格式），原来用 GET QueryString 不符合 API 规范
  5. web_search_policy() 返回结果结构化，提取 results[].content 供 RAG 直接使用
  6. 新增 get_status()：显示当前配置状态，方便调试
"""

import json
import os
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional


# ═══════════════════════════════════════════════════════════════
# 本地政策知识库
# ═══════════════════════════════════════════════════════════════

POLICIES = {
    "remote_work": {
        "title": "Remote Work Policy",
        "version": "2.1",
        "rules": [
            "Employees may work remotely up to 3 days per week.",
            "Manager approval required for 4+ remote days.",
            "Must be available during core hours 10:00-15:00.",
        ],
    },
    "travel": {
        "title": "Business Travel Policy",
        "version": "1.5",
        "rules": [
            "All travel must be pre-approved by direct manager.",
            "Economy class for flights under 6 hours.",
            "Per diem: $75/day domestic, $120/day international.",
            "Receipts required for expenses over $25.",
        ],
    },
    "expense": {
        "title": "Expense Reimbursement Policy",
        "version": "3.0",
        "rules": [
            "Submit expenses within 30 days of purchase.",
            "Manager approval for items over $500.",
            "VP approval for items over $5,000.",
            "No reimbursement for alcohol without client event.",
        ],
    },
}


# ═══════════════════════════════════════════════════════════════
# 配置加载
# ═══════════════════════════════════════════════════════════════

def _load_policy_config() -> Dict:
    """
    从项目根目录的 config.json 读取 tools.policy_api 配置。
    找不到文件或字段时返回空 dict，不抛异常。
    """
    # tools/ 目录的上一级是项目根目录
    root = Path(__file__).resolve().parent.parent
    config_path = root / "config.json"

    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            return cfg.get("tools", {}).get("policy_api", {})
        except (json.JSONDecodeError, OSError):
            pass
    return {}


# ═══════════════════════════════════════════════════════════════
# PolicyAPI
# ═══════════════════════════════════════════════════════════════

class PolicyAPI:
    """
    企业政策工具，支持：
      - 本地政策库精确/模糊查询
      - 合规检查
      - Tavily 实时联网搜索（需配置 api_key + web_search_enabled=true）
      - 混合查询（本地优先，找不到时联网兜底）
    """

    def __init__(self, tavily_api_key: Optional[str] = None):
        # 修复1：从 config.json 读取配置
        cfg = _load_policy_config()

        # 修复2：优先级 构造参数 > config.json > 环境变量
        self.tavily_api_key = (
            tavily_api_key
            or cfg.get("tavily_api_key")
            or os.environ.get("TAVILY_API_KEY")
            or ""
        )

        self.tavily_base_url = cfg.get(
            "tavily_base_url",
            "https://api.tavily.com/v1/search",
        )

        # 修复3：web_search_enabled 开关，默认 false 不联网
        self.web_search_enabled: bool = cfg.get("web_search_enabled", False)

        self.timeout: int = cfg.get("timeout", 10)
        self.user_agent = "EnterpriseMultiAgent/2.0"

    # ═══════════════════════════════════════════════════════════════
    # 本地政策查询
    # ═══════════════════════════════════════════════════════════════

    def query(self, topic: str) -> Dict:
        """查询本地政策知识库（精确匹配 + 模糊匹配）"""
        topic = topic.lower().strip()

        # 精确匹配
        if topic in POLICIES:
            return {
                "status": "ok",
                "source": "local_policy_db",
                "policy": POLICIES[topic],
            }

        # 模糊匹配
        for key, val in POLICIES.items():
            if topic in key or key in topic:
                return {
                    "status": "ok",
                    "source": "local_policy_db",
                    "policy": val,
                }

        return {
            "status": "not_found",
            "message": f"No local policy found for '{topic}'",
        }

    # ═══════════════════════════════════════════════════════════════
    # 合规检查
    # ═══════════════════════════════════════════════════════════════

    def check_compliance(self, action: str, amount: float = 0) -> Dict:
        """根据本地规则做合规判断"""
        action = action.lower()

        if "travel" in action and amount > 5000:
            return {
                "compliant": False,
                "reason": "International travel >$5,000 requires VP approval.",
                "policy_ref": "travel v1.5",
            }

        if "expense" in action and amount > 500:
            return {
                "compliant": False,
                "reason": "Expense >$500 requires manager approval.",
                "policy_ref": "expense v3.0",
            }

        if "remote" in action and amount > 3:
            return {
                "compliant": False,
                "reason": "More than 3 remote days per week requires manager approval.",
                "policy_ref": "remote_work v2.1",
            }

        return {
            "compliant": True,
            "reason": "Within policy limits.",
            "policy_ref": "general",
        }

    # ═══════════════════════════════════════════════════════════════
    # Tavily 联网搜索
    # ═══════════════════════════════════════════════════════════════

    def web_search_policy(self, query: str) -> Dict:
        """
        使用 Tavily API 实时联网搜索政策信息。

        修复3：先检查 web_search_enabled，关闭时直接返回禁用提示
        修复4：改用 POST + JSON body（Tavily 官方推荐格式）
               原来用 GET QueryString 不符合 Tavily v1 API 规范
        修复5：从结果中提取 content 字段，供 RAG 直接使用
        """
        # 开关检查
        if not self.web_search_enabled:
            return {
                "status": "disabled",
                "message": (
                    "Web search is disabled. "
                    "Set tools.policy_api.web_search_enabled=true in config.json to enable."
                ),
            }

        # API Key 检查
        if not self.tavily_api_key:
            return {
                "status": "error",
                "message": (
                    "Tavily API key not configured. "
                    "Set tools.policy_api.tavily_api_key in config.json "
                    "or set environment variable TAVILY_API_KEY."
                ),
            }

        try:
            # 修复4：POST + JSON body（官方格式）
            payload = json.dumps({
                "query": query,
                "search_depth": "basic",
                "max_results": 5,
            }).encode("utf-8")

            req = urllib.request.Request(
                self.tavily_base_url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.tavily_api_key}",
                    "User-Agent": self.user_agent,
                },
            )

            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            # 修复5：提取结构化内容
            raw_results = data.get("results", [])
            extracted = [
                {
                    "title":   r.get("title", ""),
                    "url":     r.get("url", ""),
                    "content": r.get("content", ""),
                    "score":   r.get("score", 0.0),
                }
                for r in raw_results
            ]

            return {
                "status": "ok",
                "source": "tavily",
                "query": query,
                "results": extracted,
                # 为 RAG 提供的纯文本列表
                "rag_texts": [r["content"] for r in extracted if r["content"]],
            }

        except Exception as e:
            return {
                "status": "error",
                "message": str(e),
            }

    # ═══════════════════════════════════════════════════════════════
    # 混合查询（本地优先 → 联网兜底）
    # ═══════════════════════════════════════════════════════════════

    def smart_query(self, topic: str) -> Dict:
        """
        混合查询策略：
          1. 先查本地政策知识库
          2. 本地找不到 且 web_search_enabled=true → 调用 Tavily 联网搜索
          3. 联网也关闭时 → 返回 not_found
        """
        local = self.query(topic)

        if local["status"] == "ok":
            return local

        # 本地未找到，尝试联网
        if self.web_search_enabled:
            print(f"  [policy_api] Local miss for '{topic}', falling back to Tavily web search")
            return self.web_search_policy(topic)

        # 联网关闭，直接返回 not_found
        return {
            "status": "not_found",
            "message": (
                f"'{topic}' not found in local policy database. "
                "Enable web_search in config.json to search online."
            ),
        }

    # ═══════════════════════════════════════════════════════════════
    # 工具方法
    # ═══════════════════════════════════════════════════════════════

    def list_topics(self) -> List[str]:
        """返回本地知识库中的所有政策主题"""
        return list(POLICIES.keys())

    def get_status(self) -> Dict:
        """
        修复6：返回当前配置状态，方便在 main.py 中做健康检查。

        示例输出：
            {
                "web_search_enabled": false,
                "tavily_key_set": false,
                "local_topics": ["remote_work", "travel", "expense"],
                "tavily_base_url": "https://api.tavily.com/v1/search"
            }
        """
        return {
            "web_search_enabled": self.web_search_enabled,
            "tavily_key_set": bool(self.tavily_api_key),
            "local_topics": self.list_topics(),
            "tavily_base_url": self.tavily_base_url,
            "timeout": self.timeout,
        }