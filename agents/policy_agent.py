"""
Enterprise Policy Agent  v2.0
==============================
修复内容：
  1. llm.chat() context 参数对齐 llm.py 的 {"retrieved_docs": [...]} 格式
  2. RAG 统一走 context_manager.to_llm_context() 注入，移除手动拼接冗余
  3. _extract_decision() 逻辑修复：兜底改为 "rejected"（合规安全原则）
  4. _on_query 接入 context_manager，补齐任务/决策上下文
  5. 后台任务加 try/except，异常时写入失败状态而非静默卡死
  6. prompt 中的 RAG 内容不再手动拼接，由 llm.py._inject_context() 统一处理
"""

import time
from typing import List, Dict, Optional

from .base_agent import BaseAgent

# 修复：RAGEngine 导入加 try/except 保护
# 原来顶层裸导入，rag 模块任何问题都会导致整个 agents 包加载失败
try:
    from rag.rag_engine import RAGEngine
    _RAG_AVAILABLE = True
except Exception:
    RAGEngine      = None
    _RAG_AVAILABLE = False


class PolicyAgent(BaseAgent):

    # ═══════════════════════════════════════════════════════════════
    # 初始化
    # ═══════════════════════════════════════════════════════════════

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # RAG 不可用时 self.rag = None，各方法内部会判断跳过
        self.rag = RAGEngine() if _RAG_AVAILABLE else None

    # ═══════════════════════════════════════════════════════════════
    # 协议审批处理
    # ═══════════════════════════════════════════════════════════════

    def _on_protocol_request(self, msg: dict, ctx: dict):

        proto       = msg.get("protocol", {})
        ptype       = proto.get("type", "")
        request_id  = proto.get("request_id", "")
        payload     = msg.get("payload", {})

        # ── PLAN APPROVAL ────────────────────────────────────────
        if ptype == "plan_approval":
            self._handle_plan_approval(msg, ctx, request_id, payload)
            return

        # ── SHUTDOWN ─────────────────────────────────────────────
        if ptype == "shutdown":
            print(f"  [policy] Approving shutdown request {request_id}")
            self.vote_approval(request_id, "approved", "Policy system shutdown compliant.")
            return

        # ── fallback ─────────────────────────────────────────────
        super()._on_protocol_request(msg, ctx)

    def _handle_plan_approval(
            self,
            msg: dict,
            ctx: dict,
            request_id: str,
            payload: dict,
    ):
        plan = payload.get("plan", "")
        print(f"\n  [policy] Reviewing enterprise plan:")
        print(f"  [policy] -> {plan}")

        # ── Step 1: RAG 检索 ──────────────────────────────────────
        retrieved_docs = self.rag.search(plan, top_k=5) if self.rag else []
        print(f"  [policy] Retrieved {len(retrieved_docs)} policy docs")

        # ── Step 2: 构建 context（对齐 llm.py 格式）──────────────
        # 修复1：原来传 {"layer": 2, "rag_enabled": True}，llm.py 完全不识别
        # 现在：通过 context_manager.to_llm_context() 生成标准格式，
        #       再追加 RAG 检索结果，统一由 llm.py._inject_context() 注入 prompt
        llm_context = self._build_llm_context(
            rag_docs=self._format_rag_docs(retrieved_docs),
            extra_meta={"request_id": request_id},
        )

        # ── Step 3: 构建合规审查 prompt（不再手动拼 RAG 内容）────
        # 修复2：原来手动 _build_rag_context() 拼进 prompt，与 llm.py 的注入双重冗余
        # 现在：prompt 只描述任务，RAG 内容统一由 llm_context 注入
        # RAG 未检索到文档时的兜底说明（避免 Qwen 回复"请提供文档"）
        has_rag = len(retrieved_docs) > 0
        rag_guidance = (
            "Use the retrieved company policies above to inform your decision."
            if has_rag else
            "No specific company policies are available. Apply general enterprise "
            "governance principles: routine operational plans (onboarding, hiring, "
            "standard workflows) are APPROVED unless they contain clear violations "
            "such as illegal activity, data breach risk, or financial fraud."
        )

        prompt = (
            "You are a senior enterprise compliance officer.\n\n"
            "Review the following business plan and make a clear approval decision.\n\n"
            "## Business Plan\n"
            f"{plan}\n\n"
            f"## Policy Guidance\n{rag_guidance}\n\n"
            "## Instructions\n"
            "You MUST output a decision. Do NOT ask for more information.\n"
            "- Routine enterprise plans → DECISION: APPROVED\n"
            "- Plans with clear violations → DECISION: REJECTED\n\n"
            "Return EXACTLY in this format:\n"
            "DECISION: APPROVED\n"
            "POLICY_REF: general enterprise policy\n"
            "RISK_LEVEL: LOW\n"
            "REASON: brief explanation\n"
            "CONDITIONS: NONE"
        )

        # ── Step 4: LLM 合规审查 ──────────────────────────────────
        response = self.llm.chat(
            agent_role=self.name,
            prompt=prompt,
            context=llm_context,         # 修复：标准格式
            history=ctx.get("history"),  # 多轮对话 history
        )

        print(f"\n  [policy] LLM Compliance Result:")
        print(response)

        # ── Step 5: 决策提取 & 投票 ───────────────────────────────
        decision = self._extract_decision(response)
        print(f"  [policy] FINAL DECISION: {decision.upper()}")
        self.vote_approval(request_id, decision, response)

    # ═══════════════════════════════════════════════════════════════
    # 员工政策问答
    # ═══════════════════════════════════════════════════════════════

    def _on_query(self, msg: dict, ctx: dict):

        query = msg["payload"].get("query", "")
        print(f"\n  [policy] Enterprise RAG Query:")
        print(f"  [policy] -> {query}")

        # ── Step 1: RAG 检索 ──────────────────────────────────────
        retrieved_docs = self.rag.search(query, top_k=5) if self.rag else []

        # ── Step 2: 构建 context（修复4：接入 context_manager）───
        # 原来：直接构造裸 dict，缺少任务状态和决策历史
        # 现在：通过 context_manager 获取完整企业上下文
        llm_context = self._build_llm_context(
            rag_docs=self._format_rag_docs(retrieved_docs),
        )

        # ── Step 3: QA prompt ─────────────────────────────────────
        prompt = (
            "You are an enterprise policy assistant.\n\n"
            "Answer the employee's question using ONLY the official company "
            "documents provided in the context above.\n\n"
            "## Employee Question\n"
            f"{query}\n\n"
            "## Answer Requirements\n"
            "Provide:\n"
            "1. Accurate answer based on retrieved company documents\n"
            "2. Specific policy references\n"
            "3. Any approval requirements the employee needs to follow\n"
            "4. Any compliance risks to be aware of\n\n"
            "If the information is not found in the retrieved documents, "
            "respond with:\n"
            "\"Information not found in enterprise knowledge base.\""
        )

        # ── Step 4: LLM 回答 ──────────────────────────────────────
        response = self.llm.chat(
            agent_role=self.name,
            prompt=prompt,
            context=llm_context,
            history=ctx.get("history"),
        )

        print(f"\n  [policy] Enterprise QA Response:")
        print(response)

        # ── Step 5: 回复发起方 ────────────────────────────────────
        self.send(
            msg["from"],
            "query_response",
            {
                "query": query,
                "response": response,
                "retrieved_docs": retrieved_docs,
                "rag_used": True,
            }
        )

    # ═══════════════════════════════════════════════════════════════
    # 后台合规任务
    # ═══════════════════════════════════════════════════════════════

    def _on_task_assignment(self, msg: dict, ctx: dict):

        super()._on_task_assignment(msg, ctx)

        task_id = msg["payload"].get("task_id")
        task    = self.tm.get_task(task_id)

        if not task:
            return

        if "compliance" not in task["name"].lower():
            return

        print(f"\n  [policy] Starting compliance background task")
        print(f"  [policy] -> {task['name']}")

        def _do_compliance_review():
            # 修复5：原来裸闭包无异常处理，出错会静默卡死
            try:
                time.sleep(1)

                docs = self.rag.search(task["name"], top_k=3) if self.rag else []

                llm_context = self._build_llm_context(
                    rag_docs=self._format_rag_docs(docs),
                    extra_meta={"background_task": True, "task_id": task_id},
                )

                prompt = (
                    "You are an enterprise compliance auditor.\n\n"
                    "Review the following compliance task using the retrieved "
                    "company policies provided in the context.\n\n"
                    "## Compliance Task\n"
                    f"{task['name']}\n\n"
                    "Determine:\n"
                    "- Compliance status (COMPLIANT / NON-COMPLIANT)\n"
                    "- Risk level (LOW / MEDIUM / HIGH)\n"
                    "- Key findings\n"
                    "- Recommended actions"
                )

                review = self.llm.chat(
                    agent_role=self.name,
                    prompt=prompt,
                    context=llm_context,
                )

                return {
                    "status": "completed",
                    "task": task["name"],
                    "review": review,
                    "reviewed_docs": docs,
                    "rag_used": True,
                }

            except Exception as e:
                # 修复5：异常时返回失败状态，而非静默卡死
                print(f"  [policy] Background compliance task ERROR: {e}")
                return {
                    "status": "failed",
                    "task": task["name"],
                    "error": str(e),
                    "rag_used": False,
                }

        self.submit_background(
            task_id,
            _do_compliance_review,
            callback_to=self.name,
        )

    # ═══════════════════════════════════════════════════════════════
    # 内部工具方法
    # ═══════════════════════════════════════════════════════════════

    def _build_llm_context(
            self,
            rag_docs: Optional[List[str]] = None,
            extra_meta: Optional[Dict] = None,
    ) -> dict:
        """
        生成符合 llm.py chat() 期望的 context 参数。

        如果 BaseAgent 持有 context_manager，则通过 to_llm_context()
        获取完整企业上下文（任务状态、决策历史）并附加 RAG 文档。
        否则退化为只包含 RAG 文档的最小 context。
        """
        # 有 context_manager（标准路径）
        if hasattr(self, "context_manager") and self.context_manager is not None:
            messages = []
            if hasattr(self, "message_bus") and self.message_bus is not None:
                messages = self.message_bus.get_messages(self.name) or []

            ctx = self.context_manager.to_llm_context(
                agent=self.name,
                messages=messages,
                layer=2,
                rag_docs=rag_docs or [],
            )
            if extra_meta:
                ctx.setdefault("metadata", {}).update(extra_meta)
            return ctx

        # 退化路径：只有 RAG 文档
        return {
            "retrieved_docs": rag_docs or [],
            "metadata": extra_meta or {},
        }

    def _format_rag_docs(self, docs: List[Dict]) -> List[str]:
        """
        将 RAGEngine 返回的 doc 列表转换为纯文本列表，
        供 context_manager.to_llm_context() 的 rag_docs 参数使用。

        RAGEngine 返回格式：[{"source": "...", "text": "...", "score": ...}, ...]
        目标格式：["SOURCE: ...\n\nCONTENT:\n...", ...]
        """
        if not docs:
            return []

        result = []
        for i, doc in enumerate(docs, start=1):
            source  = doc.get("source", "unknown")
            text    = doc.get("text", "").strip()
            score   = doc.get("score")

            score_str = f" (relevance: {score:.2f})" if isinstance(score, float) else ""
            result.append(
                f"[Policy Document {i}] SOURCE: {source}{score_str}\n\n{text}"
            )

        return result

    def _extract_decision(self, response: str) -> str:
        """
        从 LLM 响应中提取 APPROVED / REJECTED。

        修复3：
        - 原来兜底是 "approved"，合规审查失败应该兜底拒绝
        - 原来 APPROVED/REJECTED 同时出现时结果不稳定
        - 现在：精确匹配 "DECISION: APPROVED/REJECTED" 行，
          找不到时兜底为 "rejected"（安全原则：宁可拒绝，不可误批）
        """
        for line in response.splitlines():
            line_upper = line.strip().upper()
            if line_upper.startswith("DECISION:"):
                if "APPROVED" in line_upper:
                    return "approved"
                if "REJECTED" in line_upper:
                    return "rejected"

        # 兜底：全文搜索（原逻辑降级备用）
        text = response.upper()
        if "REJECTED" in text:
            return "rejected"
        if "APPROVED" in text:
            return "approved"

        # 修复3：原来兜底是 "approved"，改为 "rejected"
        print("  [policy] WARNING: Could not extract decision, defaulting to REJECTED")
        return "rejected"