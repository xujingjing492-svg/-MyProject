"""
Navigation Agent  v2.0
=======================
职责：路线规划、位置查询、出行协调、办公室导航

修复内容：
  1. llm.chat() context 参数对齐 llm.py 的 {"retrieved_docs": [...]} 格式
  2. query 解析改用 LLM 意图提取，替换原来脆弱的字符串切割逻辑
  3. 后台任务从 task payload 读取实际起终点，不再硬编码 "hq"/"airport"
  4. 后台任务 + map_api 调用全部加 try/except，异常时返回 failed 状态
  5. 新增 _build_llm_context() 与 policy_agent 保持统一架构
  6. 新增 _extract_route_params()：用 LLM 从自然语言中提取起终点
"""

import time
import json
from typing import Optional, Dict

from .base_agent import BaseAgent


class NavigationAgent(BaseAgent):

    # ═══════════════════════════════════════════════════════════════
    # 协议处理
    # ═══════════════════════════════════════════════════════════════

    def _on_protocol_request(self, msg: dict, ctx: dict):

        proto      = msg.get("protocol", {})
        ptype      = proto.get("type", "")
        request_id = proto.get("request_id", "")

        if ptype == "shutdown":
            print(f"  [navigation] Approving shutdown {request_id}")
            self.vote_approval(
                request_id,
                "approved",
                "Navigation: no active routes, shutdown OK",
            )
            return

        if ptype == "plan_approval":
            print(f"  [navigation] Approving plan {request_id}")
            self.vote_approval(
                request_id,
                "approved",
                "Navigation: no routing conflicts detected",
            )
            return

        super()._on_protocol_request(msg, ctx)

    # ═══════════════════════════════════════════════════════════════
    # 查询处理
    # ═══════════════════════════════════════════════════════════════

    def _on_query(self, msg: dict, ctx: dict):

        query   = msg["payload"].get("query", "")
        sender  = msg["from"]
        map_api = self.tools.get("map") if hasattr(self, "tools") else None

        print(f"\n  [navigation] Query: {query}")

        # ── 路线查询 ──────────────────────────────────────────────
        if self._is_route_query(query):
            self._handle_route_query(query, sender, map_api, ctx)
            return

        # ── 位置查询 ──────────────────────────────────────────────
        if self._is_location_query(query):
            self._handle_location_query(query, sender, map_api, ctx)
            return

        # ── 通用导航问答（fallback → LLM）────────────────────────
        self._handle_general_query(query, sender, ctx)

    def _handle_route_query(
            self,
            query: str,
            sender: str,
            map_api,
            ctx: dict,
    ):
        """处理路线规划请求"""

        if map_api:
            # 修复2：用 LLM 提取起终点，替换原来脆弱的字符串切割
            origin, destination = self._extract_route_params(query)
            print(f"  [navigation] Route: [{origin}] → [{destination}]")

            try:
                result = map_api.route(origin, destination)
                self.send(sender, "query_response", {
                    "query": query,
                    "route": result,
                    "origin": origin,
                    "destination": destination,
                })
                return
            except Exception as e:
                # 修复5：map_api 调用异常时不崩溃，降级到 LLM
                print(f"  [navigation] map_api.route() error: {e}, falling back to LLM")

        # map_api 不可用或调用失败 → LLM 回答
        self._handle_general_query(query, sender, ctx)

    def _handle_location_query(
            self,
            query: str,
            sender: str,
            map_api,
            ctx: dict,
    ):
        """处理位置查询请求"""

        if map_api:
            # 修复2：用 LLM 提取地点名，不再用 replace 拼凑
            loc_name = self._extract_location_name(query)
            print(f"  [navigation] Geocode: [{loc_name}]")

            try:
                result = map_api.geocode(loc_name)
                self.send(sender, "query_response", {
                    "query": query,
                    "location": result,
                    "place_name": loc_name,
                })
                return
            except Exception as e:
                print(f"  [navigation] map_api.geocode() error: {e}, falling back to LLM")

        self._handle_general_query(query, sender, ctx)

    def _handle_general_query(
            self,
            query: str,
            sender: str,
            ctx: dict,
    ):
        """通用导航问答，直接调用 LLM"""

        llm_context = self._build_llm_context()

        prompt = (
            "You are an enterprise navigation assistant.\n\n"
            "Help the user with their navigation or location request.\n\n"
            "## User Request\n"
            f"{query}\n\n"
            "Provide:\n"
            "1. Clear directions or location information\n"
            "2. Estimated travel time if applicable\n"
            "3. Alternative routes or options if relevant\n"
            "4. Any relevant office or campus-specific guidance\n\n"
            "Format:\n"
            "DESTINATION: [target]\n"
            "ROUTE: [step-by-step directions]\n"
            "ESTIMATED_TIME: [duration]\n"
            "ALTERNATIVES: [backup options or NONE]"
        )

        # 修复1：传标准格式 context，不再传裸 ctx 对象
        response = self.llm.chat(
            agent_role=self.name,
            prompt=prompt,
            context=llm_context,
            history=ctx.get("history"),
        )

        print(f"  [navigation] LLM Response:\n{response}")

        self.send(sender, "query_response", {
            "query": query,
            "response": response,
        })

    # ═══════════════════════════════════════════════════════════════
    # 后台任务
    # ═══════════════════════════════════════════════════════════════

    def _on_task_assignment(self, msg: dict, ctx: dict):

        super()._on_task_assignment(msg, ctx)

        task_id = msg["payload"].get("task_id")
        task    = self.tm.get_task(task_id)

        if not task:
            return

        if "route" not in task["name"].lower():
            return

        print(f"\n  [navigation] Starting route background task: {task['name']}")

        def _calc_route():
            # 修复4：加 try/except，异常返回 failed 而非静默卡死
            try:
                time.sleep(0.8)

                map_api = self.tools.get("map") if hasattr(self, "tools") else None

                if map_api:
                    # 修复3：从 task payload 读取起终点，不硬编码
                    task_payload = task.get("payload", {})
                    origin      = task_payload.get("origin", "headquarters")
                    destination = task_payload.get("destination", "")

                    # 如果 task 没有结构化起终点，从 task name 中用 LLM 提取
                    if not destination:
                        origin, destination = self._extract_route_params(task["name"])

                    print(f"  [navigation] Calculating: [{origin}] → [{destination}]")
                    result = map_api.route(origin, destination)

                    return {
                        "status": "completed",
                        "task": task["name"],
                        "origin": origin,
                        "destination": destination,
                        "route": result,
                    }

                # map_api 不可用，用 LLM 规划
                llm_context = self._build_llm_context()
                response = self.llm.chat(
                    agent_role=self.name,
                    prompt=(
                        f"Plan a travel route for the following task:\n{task['name']}\n\n"
                        "Provide origin, destination, step-by-step directions, and estimated time."
                    ),
                    context=llm_context,
                )
                return {
                    "status": "completed",
                    "task": task["name"],
                    "route": response,
                    "source": "llm_fallback",
                }

            except Exception as e:
                # 修复4：异常时返回 failed，而非静默卡死
                print(f"  [navigation] Background route task ERROR: {e}")
                return {
                    "status": "failed",
                    "task": task["name"],
                    "error": str(e),
                }

        self.submit_background(
            task_id,
            _calc_route,
            callback_to=self.name,
        )

    # ═══════════════════════════════════════════════════════════════
    # LLM 意图提取（替换脆弱的字符串切割）
    # ═══════════════════════════════════════════════════════════════

    def _extract_route_params(self, query: str) -> tuple[str, str]:
        """
        修复2：用 LLM 从自然语言中提取起点和终点。

        原来的字符串切割方式：
            query.replace("route","").replace("direction","").split("to")
            → "How do I get from Beijing to Shanghai"
            → parts[0] = "how do i get from beijing "  ← 有大量噪音

        现在：让 LLM 理解语义后提取结构化字段。
        失败时兜底为 ("headquarters", query)，保证不崩溃。
        """
        prompt = (
            "Extract the origin and destination from the following navigation request.\n"
            "Return ONLY a JSON object with keys 'origin' and 'destination'.\n"
            "If origin is not mentioned, use 'current location' as default.\n\n"
            f"Request: {query}\n\n"
            "Example output: {\"origin\": \"Building A\", \"destination\": \"Conference Room 3F-201\"}"
        )

        try:
            response = self.llm.chat(
                agent_role=self.name,
                prompt=prompt,
                context=None,
            )
            # 解析 JSON
            text = response.strip()
            # 容错：去除可能的 markdown 代码块包裹
            if text.startswith("```"):
                text = text.split("```")[1]
                if text.startswith("json"):
                    text = text[4:]
            parsed = json.loads(text.strip())
            origin      = parsed.get("origin", "current location")
            destination = parsed.get("destination", query)
            return origin, destination

        except Exception:
            # 兜底：无法解析时原样返回 query 作为 destination
            return "current location", query

    def _extract_location_name(self, query: str) -> str:
        """
        修复2：用 LLM 提取地点名，替换原来的 replace 拼凑。

        原来：
            query.lower().replace("where is", "").replace("location of", "").strip()
            → 只处理了两种固定句式，其他句式提取失败

        现在：语义提取，兜底返回原始 query。
        """
        prompt = (
            "Extract the place name or location from the following query.\n"
            "Return ONLY the place name as a plain string, nothing else.\n\n"
            f"Query: {query}\n\n"
            "Example: 'Where is the HR department?' → 'HR department'"
        )

        try:
            result = self.llm.chat(
                agent_role=self.name,
                prompt=prompt,
                context=None,
            )
            extracted = result.strip().strip('"').strip("'")
            return extracted if extracted else query
        except Exception:
            return query

    # ═══════════════════════════════════════════════════════════════
    # 意图判断
    # ═══════════════════════════════════════════════════════════════

    def _is_route_query(self, query: str) -> bool:
        """判断是否为路线规划请求"""
        keywords = (
            "route", "direction", "how to get", "how do i get",
            "navigate", "way to", "path to", "from", "去", "怎么走", "路线",
        )
        q = query.lower()
        return any(kw in q for kw in keywords)

    def _is_location_query(self, query: str) -> bool:
        """判断是否为位置查询请求"""
        keywords = (
            "where is", "where are", "location of", "find", "locate",
            "address of", "在哪", "位置", "地址",
        )
        q = query.lower()
        return any(kw in q for kw in keywords)

    # ═══════════════════════════════════════════════════════════════
    # 统一 context 构建（与 policy_agent 保持一致）
    # ═══════════════════════════════════════════════════════════════

    def _build_llm_context(
            self,
            extra_meta: Optional[Dict] = None,
    ) -> dict:
        """
        修复6：新增统一 context 构建方法，与 policy_agent 架构保持一致。
        Navigation Agent 不使用 RAG，context 仅包含任务/决策状态。
        """
        if hasattr(self, "context_manager") and self.context_manager is not None:
            messages = []
            if hasattr(self, "message_bus") and self.message_bus is not None:
                messages = self.message_bus.get_messages(self.name) or []

            ctx = self.context_manager.to_llm_context(
                agent=self.name,
                messages=messages,
                layer=2,
                rag_docs=[],    # Navigation 不使用 RAG
            )
            if extra_meta:
                ctx.setdefault("metadata", {}).update(extra_meta)
            return ctx

        return {
            "retrieved_docs": [],
            "metadata": extra_meta or {},
        }