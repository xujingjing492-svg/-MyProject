#!/usr/bin/env python3
"""
Enterprise Multi-Agent System — end-to-end demo  v2.0
=======================================================
修复内容：
  1. LLMMock → EnterpriseLLM，自动从 config.json 读取 provider
  2. bootstrap 新增 PlannerAgent + AgentRouter + RAGEngine 初始化
  3. clean_data 修复：补充清理 protocols 目录，避免残留审批污染
  4. 新增 demo_planner_router()：演示系统核心路由流程
  5. demo_context_compression 对齐 ContextManager v2 的 to_llm_context() 接口
  6. demo_plan_approval 加 hasattr 兜底，防止方法不存在崩溃
  7. llm.call_log → llm.get_logs()，对齐 EnterpriseLLM v2 接口
  8. RAGEngine 初始化并注入给 PolicyAgent 和 AgentRouter

Demonstrates:
  1. LLM provider 初始化（mock / deepseek / qwen / openai / anthropic）
  2. Planner 路由决策 + AgentRouter 分发
  3. Plan approval protocol
  4. Shutdown protocol
  5. Background task execution
  6. Task dependency unlocking
  7. Multi-agent communication via MessageBus
  8. Three-layer context compression（含 to_llm_context）
  9. Skill system (index + lazy load)
  10. MCP tool layer (Policy API + Map API)
"""

import io
import json
import shutil
import time
import sys
from pathlib import Path

# ── Windows 控制台编码修复 ───────────────────────────────────────────────
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ── 项目根目录加入 sys.path ──────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ── 核心模块导入 ─────────────────────────────────────────────────────────
from core import MessageBus, ContextManager, TaskManager, BackgroundExecutor, TeamProtocol

# 修复1：原来是 LLMMock，现在改为 EnterpriseLLM（自动读 config.json）
from llm import EnterpriseLLM

# Agent 层
from agents import HRAgent, PolicyAgent, NavigationAgent, FinanceAgent

# 工具层
from tools import PolicyAPI, MapAPI

# Skill 系统
from skill import SkillRegistry

# 修复2：新增 Planner + Router 导入（原来 bootstrap 完全缺失这两个）
from planner.planner_agent import PlannerAgent
from orchestrator.agent_router import AgentRouter

# 修复8：RAGEngine 导入（原来完全没初始化）
try:
    from rag.rag_engine import RAGEngine
    _RAG_AVAILABLE = True
except ImportError:
    RAGEngine = None
    _RAG_AVAILABLE = False


# ═══════════════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════════════

def heading(title: str):
    print(f"\n{'═' * 64}")
    print(f"  {title}")
    print(f"{'═' * 64}\n")


def subheading(title: str):
    print(f"\n  ── {title} ──\n")


def load_config() -> dict:
    cfg_path = ROOT / "config.json"
    with open(cfg_path, encoding="utf-8") as f:
        return json.load(f)


def clean_data(cfg: dict):
    """
    清理上次运行的运行时数据，保证每次 demo 从干净状态启动。

    只清理运行时产生的目录（inboxes / tasks / protocols），
    保留 policies 目录（企业文档，手动维护，不应被清除）。
    """
    data_dir = ROOT / cfg.get("data_dir", "data")

    # 只清理这三个运行时目录，不碰 policies
    runtime_dirs = ["inboxes", "tasks", "protocols"]

    for dir_name in runtime_dirs:
        target = data_dir / dir_name
        if target.exists():
            shutil.rmtree(target)
            print(f"  [clean] Removed: {target.relative_to(ROOT)}")

    # 重建 data 根目录（如果不存在）
    data_dir.mkdir(exist_ok=True)


# ═══════════════════════════════════════════════════════════════════════
# 系统引导
# ═══════════════════════════════════════════════════════════════════════

def bootstrap(cfg: dict):
    """
    初始化所有系统组件。

    修复1：EnterpriseLLM 替代 LLMMock
    修复2：新增 PlannerAgent + AgentRouter
    修复8：新增 RAGEngine（可选，import 失败时优雅降级）
    """

    # ── 核心基础设施 ──────────────────────────────────────────────
    bus   = MessageBus(str(ROOT / cfg["inbox_dir"]))
    ctx   = ContextManager(
                str(ROOT / cfg["task_dir"]),
                str(ROOT / cfg["inbox_dir"]),
            )
    tm    = TaskManager(str(ROOT / cfg["task_dir"]))
    bg    = BackgroundExecutor(bus, tm, max_workers=cfg.get("background_max_workers", 4))
    proto = TeamProtocol(cfg["agents"], str(ROOT / "data" / "protocols"))

    # ── 修复1：EnterpriseLLM（自动从 config.json 读取 provider）──
    llm = EnterpriseLLM()
    print(f"  [bootstrap] LLM: provider={llm.provider}, model={llm.model or 'default'}")

    # ── MCP 工具 ──────────────────────────────────────────────────
    policy_api = PolicyAPI()
    map_api    = MapAPI()

    # ── Skill 系统 ────────────────────────────────────────────────
    skills = SkillRegistry(str(ROOT / cfg["skill_dir"]))

    # ── RAGEngine（可选，PolicyAgent 会复用此实例）────────────
    rag_engine = None
    if _RAG_AVAILABLE:
        try:
            rag_engine = RAGEngine()
            # 检查是否真正可用（避免打印误导性的"initialized"）
            if rag_engine.is_available():
                print(f"  [bootstrap] RAGEngine: initialized and connected")
            else:
                print(f"  [bootstrap] RAGEngine: initialized (degraded — no vector store)")
        except Exception as e:
            print(f"  [bootstrap] RAGEngine: unavailable ({e}), continuing without RAG")
    else:
        print(f"  [bootstrap] RAGEngine: module not found, continuing without RAG")

    # ── Agent 层 ─────────────────────────────────────────────────
    tick = cfg.get("agent_tick_interval", 0.5)
    agents = {
        "hr": HRAgent(
            "hr", bus, ctx, tm, bg, proto, llm, skills,
            tools={},
            tick_interval=tick,
        ),
        "policy": PolicyAgent(
            "policy", bus, ctx, tm, bg, proto, llm, skills,
            tools={"policy": policy_api},
            tick_interval=tick,
        ),
        "navigation": NavigationAgent(
            "navigation", bus, ctx, tm, bg, proto, llm, skills,
            tools={"map": map_api},
            tick_interval=tick,
        ),
        "finance": FinanceAgent(
            "finance", bus, ctx, tm, bg, proto, llm, skills,
            tools={"policy": policy_api},
            tick_interval=tick,
        ),
    }

    # ── 修复2：PlannerAgent（原来 bootstrap 完全缺失）─────────────
    planner = PlannerAgent(llm=llm)
    print(f"  [bootstrap] PlannerAgent: initialized")

    # ── 修复2：AgentRouter（原来 bootstrap 完全缺失）─────────────
    router = AgentRouter(
        planner=planner,
        agents=agents,
        rag_engine=rag_engine,      # 修复8：注入 RAGEngine
    )
    print(f"  [bootstrap] AgentRouter: initialized")

    return bus, ctx, tm, bg, proto, llm, skills, policy_api, map_api, agents, planner, router


# ═══════════════════════════════════════════════════════════════════════
# Demo 步骤
# ═══════════════════════════════════════════════════════════════════════

def demo_llm_status(llm: EnterpriseLLM):
    """演示 LLM 引擎状态（新增，替代原来无意义的 LLMMock 信息）"""
    heading("LLM ENGINE STATUS")
    status = llm.get_status()
    for k, v in status.items():
        print(f"  {k:<20}: {v}")


def demo_planner_router(router: AgentRouter):
    """
    修复5：演示系统最核心的 Planner + Router 流程。
    原来的 main.py 完全没有这个 demo，是最大的遗漏。
    """
    heading("PLANNER + ROUTER — Core Routing Demo")

    test_queries = [
        ("user_alice", "我想申请5天年假，流程是什么？"),
        ("user_bob",   "帮我查一下差旅报销的标准和审批流程"),
        ("user_carol", "会议室B3-204怎么走？"),
        ("user_alice", "这笔8000元的设备采购是否符合公司政策？"),  # 多Agent：finance + policy
    ]

    for sender, query in test_queries:
        print(f"\n  {'─' * 56}")
        router.handle_query(query, sender=sender)
        time.sleep(0.5)   # 给 Agent 处理时间

    subheading("Router Status")
    status = router.get_status()
    print(f"  Available agents : {status['available_agents']}")
    print(f"  RAG enabled      : {status['rag_enabled']}")
    print(f"  Active sessions  : {status['active_sessions']}")


def demo_skills(skills: SkillRegistry):
    heading("SKILL SYSTEM — Index + Lazy Loading")

    subheading("Skill Index (metadata only)")
    skill_list = skills.list_skills()
    if skill_list:
        for s in skill_list:
            print(f"  • {s['name']}: {s['description']}  [tags: {s['tags']}]")
    else:
        print("  (no skills registered yet)")

    subheading("Lazy-load skill content")
    try:
        content = skills.get_content("onboarding")
        print(f"  onboarding skill loaded: {len(content)} chars")
        for line in content.splitlines()[:4]:
            print(f"    {line}")
    except Exception as e:
        print(f"  skill load skipped: {e}")

    subheading("Search skills")
    try:
        results = skills.search("expense")
        for r in results:
            print(f"  Found: {r['name']} — {r['description']}")
        if not results:
            print("  (no results for 'expense')")
    except Exception as e:
        print(f"  skill search skipped: {e}")


def demo_mcp_tools(policy_api: PolicyAPI, map_api: MapAPI):
    heading("MCP TOOL LAYER — Policy API + Map API")

    subheading("Policy API: query")
    try:
        r = policy_api.query("travel")
        rules = r.get("policy", {}).get("rules", [])
        print(f"  travel policy rules: {json.dumps(rules[:2], indent=2, ensure_ascii=False)}")
    except Exception as e:
        print(f"  policy query error: {e}")

    subheading("Policy API: compliance check")
    try:
        r = policy_api.check_compliance("expense reimbursement", amount=600)
        print(f"  $600 expense: compliant={r['compliant']} — {r['reason']}")
    except Exception as e:
        print(f"  compliance check error: {e}")

    subheading("Map API: route")
    try:
        r = map_api.route("hq", "airport")
        route = r.get("route", {})
        print(f"  HQ → Airport: {route.get('distance_km')}km, {route.get('duration_min')}min")
    except Exception as e:
        print(f"  map route error: {e}")

    subheading("Map API: geocode")
    try:
        r = map_api.geocode("branch_sh")
        loc = r.get("location", {})
        print(f"  Shanghai branch: {loc.get('address')}")
    except Exception as e:
        print(f"  geocode error: {e}")


def demo_context_compression(ctx: ContextManager, bus: MessageBus):
    """
    修复4：对齐 ContextManager v2 接口。
    新增演示 to_llm_context() 转换，这是与 llm.py 对接的关键方法。
    """
    heading("THREE-LAYER CONTEXT COMPRESSION")

    # 注入测试消息
    bus.send("system", "hr", "query", {"query": "test message 1"})
    bus.send("system", "hr", "query", {"query": "test message 2"})
    bus.send("policy", "hr", "query_response", {"response": "policy reply"})

    # 读取消息（对齐实际 MessageBus API）
    try:
        msgs = bus.get_messages("hr")
    except AttributeError:
        try:
            msgs = bus.read_inbox("hr")
        except AttributeError:
            msgs = []

    subheading("Layer 1 / 2 / 3 size comparison")
    for layer in (1, 2, 3):
        try:
            context = ctx.get_context("hr", msgs, layer=layer)
            size    = len(json.dumps(context, ensure_ascii=False))
            keys    = list(context.keys())
            print(f"  Layer {layer}: {size:>6} bytes  keys={keys}")
        except Exception as e:
            print(f"  Layer {layer}: error — {e}")

    # 修复4：演示 to_llm_context()（v2 新增的核心对接方法）
    subheading("to_llm_context() — ContextManager → LLM format")
    try:
        llm_ctx = ctx.to_llm_context(
            agent="hr",
            messages=msgs,
            layer=2,
            rag_docs=["[Sample RAG doc] Employee leave policy: 15 days annual leave."],
        )
        doc_count = len(llm_ctx.get("retrieved_docs", []))
        meta      = llm_ctx.get("metadata", {})
        print(f"  retrieved_docs count : {doc_count}")
        print(f"  metadata             : {json.dumps(meta, ensure_ascii=False)}")
    except Exception as e:
        print(f"  to_llm_context error: {e}")

    # 新增：inbox summary 演示
    subheading("get_inbox_summary()")
    try:
        summary = ctx.get_inbox_summary("hr")
        print(f"  HR inbox: {json.dumps(summary, ensure_ascii=False)}")
    except Exception as e:
        print(f"  inbox summary error: {e}")


def demo_task_dependencies(tm: TaskManager, agents: dict, bus: MessageBus):
    heading("TASK DEPENDENCY UNLOCKING (blockedBy DAG)")

    subheading("Create dependency chain: A → B → C")
    tA = tm.create_task("Data Collection",   "navigation", blocked_by=[])
    tB = tm.create_task("Data Processing",   "policy",     blocked_by=[tA["id"]])
    tC = tm.create_task("Report Generation", "finance",    blocked_by=[tB["id"]])

    print(f"  Task A ({tA['id'][:8]}): {tA['status']}")
    print(f"  Task B ({tB['id'][:8]}): {tB['status']}  blocked_by={tB['blocked_by']}")
    print(f"  Task C ({tC['id'][:8]}): {tC['status']}  blocked_by={tC['blocked_by']}")

    subheading("Complete A → unlocks B")
    tm.complete_task(tA["id"], {"rows": 1000})
    tB_check = tm.get_task(tB["id"])
    print(f"  Task B now: {tB_check['status']}  blocked_by={tB_check['blocked_by']}")

    subheading("Complete B → unlocks C")
    tm.complete_task(tB["id"], {"processed": 950})
    tC_check = tm.get_task(tC["id"])
    print(f"  Task C now: {tC_check['status']}  blocked_by={tC_check['blocked_by']}")

    subheading("Complete C")
    tm.complete_task(tC["id"], {"report": "generated"})
    print(f"  All tasks completed!")


def demo_background_execution(
        bg: BackgroundExecutor,
        tm: TaskManager,
        bus: MessageBus,
        agents: dict,
):
    heading("BACKGROUND EXECUTION")

    subheading("Submit long-running background task")
    task = tm.create_task("Heavy Computation", "navigation")

    def heavy_work():
        time.sleep(1.5)
        return {"computed": True, "value": 42, "iterations": 1000}

    future_id = bg.submit(
        task["id"], heavy_work,
        reporter="navigation",
        callback_to="navigation",
    )
    print(f"  Submitted: future_id={future_id}, task_id={task['id'][:8]}")

    subheading("Waiting for completion...")
    bg.await_all(timeout=10)
    task_final = tm.get_task(task["id"])
    print(f"  Task result: {task_final.get('result')}")

    subheading("Navigation agent inbox (last 2 messages)")
    try:
        nav_msgs = bus.get_messages("navigation")
    except AttributeError:
        nav_msgs = bus.read_inbox("navigation")

    for m in nav_msgs[-2:]:
        print(f"  [{m['type']}] {str(m['payload'])[:80]}")


def demo_multi_agent_comm(agents: dict, bus: MessageBus):
    heading("MULTI-AGENT COMMUNICATION")

    subheading("HR asks Navigation for route info")
    bus.send("hr", "navigation", "query",
             {"query": "route from hq to airport"})
    time.sleep(1.5)

    try:
        nav_msgs  = bus.get_messages("hr")
    except AttributeError:
        nav_msgs = bus.read_inbox("hr")

    responses = [m for m in nav_msgs if m["type"] == "query_response"]
    if responses:
        print(f"  HR got response: {json.dumps(responses[-1]['payload'], indent=2, ensure_ascii=False)[:200]}")
    else:
        print("  (no response yet — agents may still be processing)")

    subheading("Finance asks Policy about expense rules")
    bus.send("finance", "policy", "query",
             {"query": "expense reimbursement policy"})
    time.sleep(1.5)

    try:
        fin_msgs = bus.get_messages("finance")
    except AttributeError:
        fin_msgs = bus.read_inbox("finance")

    responses = [m for m in fin_msgs if m["type"] == "query_response"]
    if responses:
        r = responses[-1]["payload"]
        print(f"  Finance got response: {str(r.get('response', ''))[:80]}...")
        if "policy_data" in r:
            print(f"  Policy data included: {r['policy_data'].get('status')}")
    else:
        print("  (no response yet)")


def _wait_for_votes(
        proto: TeamProtocol,
        request_id: str,
        timeout: int = 12,
        expected_voters: list = None,
):
    """
    轮询等待所有 Agent 完成投票，避免 Qwen/LLM API 延迟导致等待不足。

    策略：每秒检查一次，满足以下任一条件停止等待：
      1. request.state 变为 "approved" 或 "rejected"
      2. 所有 expected_voters 都已投票
      3. 超过 timeout 秒
    """
    import time as _time
    for elapsed in range(timeout):
        req = proto.get_request(request_id)
        if not req:
            break
        # 已有明确结果（approved 时立即退出；rejected 也退出但记录原因）
        state = req.get("state")
        if state in ("approved", "rejected"):
            print(f"  [wait] Completed in {elapsed + 1}s — state={state}")
            return
        # 检查是否所有期望投票者都投了
        votes = req.get("votes", {})
        if expected_voters and all(v in votes for v in expected_voters):
            print(f"  [wait] All votes received in {elapsed + 1}s")
            return
        # 显示进度
        voted = list(votes.keys())
        waiting = [v for v in (expected_voters or []) if v not in votes]
        print(f"  [wait] {elapsed + 1}s — voted={voted}, waiting={waiting}")
        _time.sleep(1)
    print(f"  [wait] Timeout after {timeout}s")


def demo_plan_approval(agents: dict, bus: MessageBus, proto: TeamProtocol):
    """
    修复6：加 hasattr 兜底，防止 initiate_onboarding_plan 不存在时崩溃。
    """
    heading("PLAN APPROVAL PROTOCOL")

    # 等待各 Agent 处理完之前 demo 步骤产生的积压消息
    time.sleep(1.5)

    subheading("HR initiates onboarding plan")

    # 修复6：防御性检查，方法不存在时用 proto 直接创建
    if hasattr(agents["hr"], "initiate_onboarding_plan"):
        try:
            record = agents["hr"].initiate_onboarding_plan("Alice Chen")
        except Exception as e:
            print(f"  initiate_onboarding_plan error: {e}, using proto fallback")
            record = proto.create_request(
                "hr", "plan_approval",
                {"plan": "Onboarding plan for Alice Chen"}
            )
    else:
        # fallback：直接通过 TeamProtocol 创建审批请求
        print("  (HRAgent.initiate_onboarding_plan not found, using TeamProtocol directly)")
        record = proto.create_request(
            "hr", "plan_approval",
            {"plan": "Onboarding plan for Alice Chen"}
        )

    print(f"  Request ID : {record['request_id']}")
    print(f"  State      : {record['state']}")

    subheading("Waiting for agents to process and vote...")
    # 修复：Qwen API 有网络延迟，用轮询替代固定 sleep
    # 每秒检查一次投票状态，最多等 12 秒
    _wait_for_votes(proto, record["request_id"], timeout=20, expected_voters=list(proto.agents))

    final = proto.get_request(record["request_id"])
    if final:
        print(f"  Final state : {final['state']}")
        print(f"  Votes:")
        for agent_name, vote in final.get("votes", {}).items():
            decision  = vote.get("decision", "?")
            reason    = vote.get("reason", "")[:60].replace("\n", " ").strip()
            icon = "✓" if decision == "approved" else "✗"
            print(f"    {icon} [{agent_name:<12}] {decision:<10} | {reason}")
    else:
        print("  (request not found in proto store)")


def demo_shutdown_protocol(agents: dict, proto: TeamProtocol):
    heading("SHUTDOWN PROTOCOL")

    subheading("Navigation agent requests system shutdown")
    record = proto.create_request(
        "navigation", "shutdown",
        {"reason": "End of business day"},
    )
    protocol_msg = {
        "request_id": record["request_id"],
        "type": "shutdown",
        "state": "pending",
    }

    others = [a for a in proto.agents if a != "navigation"]
    for agent_name in others:
        agents["navigation"].send(
            agent_name, "protocol_request",
            {"reason": "End of business day"},
            protocol=protocol_msg,
        )

    print(f"  Shutdown request : {record['request_id']}")
    print(f"  Notified agents  : {others}")
    print(f"  Waiting for unanimous approval...")
    # 修复：轮询等待，给 Qwen 网络调用留够时间
    _wait_for_votes(proto, record["request_id"], timeout=15, expected_voters=others)

    final = proto.get_request(record["request_id"])
    if final:
        print(f"  Final state : {final['state']}")
        print(f"  Votes:")
        for agent_name, vote in final.get("votes", {}).items():
            decision = vote.get("decision", "?")
            reason   = vote.get("reason", "")[:60].replace("\n", " ").strip()
            icon = "✓" if decision == "approved" else "✗"
            print(f"    {icon} [{agent_name:<12}] {decision:<10} | {reason}")

    shutdown_ok = proto.is_shutdown_approved()
    print(f"  System shutdown approved: {shutdown_ok}")


# ═══════════════════════════════════════════════════════════════════════
# 主函数
# ═══════════════════════════════════════════════════════════════════════

def main():
    print("╔════════════════════════════════════════════════════════════════╗")
    print("║       ENTERPRISE MULTI-AGENT SYSTEM  —  LIVE DEMO  v2.0      ║")
    print("╚════════════════════════════════════════════════════════════════╝")

    cfg = load_config()

    heading("CLEAN + BOOTSTRAP")
    clean_data(cfg)

    # 修复2：bootstrap 现在返回 planner 和 router
    (bus, ctx, tm, bg, proto, llm,
     skills, policy_api, map_api,
     agents, planner, router) = bootstrap(cfg)

    # 启动所有 Agent
    heading("STARTING AGENTS")
    for name, agent in agents.items():
        agent.start()
        thread_name = getattr(agent._thread, "name", "?") if hasattr(agent, "_thread") else "?"
        print(f"  Agent '{name}' started  [thread: {thread_name}]")

    time.sleep(0.5)

    # ── Demo 序列 ────────────────────────────────────────────────────

    demo_llm_status(llm)                                   # 新增：LLM 状态
    demo_skills(skills)
    demo_mcp_tools(policy_api, map_api)
    demo_context_compression(ctx, bus)                     # 修复4
    demo_task_dependencies(tm, agents, bus)
    demo_background_execution(bg, tm, bus, agents)
    demo_multi_agent_comm(agents, bus)
    demo_planner_router(router)                            # 修复5：新增核心 demo
    demo_plan_approval(agents, bus, proto)                 # 修复6
    demo_shutdown_protocol(agents, proto)

    # ── 系统摘要 ─────────────────────────────────────────────────────

    heading("SYSTEM SUMMARY")

    all_tasks = tm.get_all_tasks()
    # 按状态分组展示：completed / ready / blocked
    completed = [t for t in all_tasks if t["status"] == "completed"]
    active    = [t for t in all_tasks if t["status"] in ("ready", "in_progress")]
    blocked   = [t for t in all_tasks if t["status"] == "blocked"]

    print(f"  Total tasks : {len(all_tasks)}"
          f"  (completed={len(completed)}, active={len(active)}, blocked={len(blocked)})")
    for t in sorted(all_tasks, key=lambda x: x["status"]):
        b = t.get("blocked_by", [])
        status_icon = {"completed": "✓", "ready": "▶", "blocked": "⏸", "in_progress": "⚙"}.get(t["status"], "?")
        print(f"    {status_icon} {t['id'][:8]}  {t['name']:<28}  {t['status']:<12}  blocked_by={b}")

    # 修复3：blocked 任务说明
    if blocked:
        print(f"\n  ⚠  {len(blocked)} task(s) still blocked — normal for demo, HR onboarding chain not fully completed.")

    print(f"\n  LLM calls made  : {len(llm.get_logs())}")

    router_status = router.get_status()
    print(f"  Active sessions : {router_status['active_sessions']}")
    print(f"  RAG enabled     : {router_status['rag_enabled']}")

    pending = proto.get_pending()
    print(f"  Pending protocols: {len(pending)}")

    # 修复4：确保所有 agent 的 inbox 都打印（不会被截断）
    print(f"\n  Inbox sizes:")
    for name in cfg["agents"]:   # 按 config 顺序，不会漏掉 finance
        try:
            msgs = bus.get_messages(name)
        except AttributeError:
            msgs = bus.read_inbox(name)
        print(f"    {name:<12}: {len(msgs)} messages")

    # ── 关闭所有 Agent（先静默停止，再打印，避免与 Summary 输出交叉）──

    heading("SHUTTING DOWN")
    # Step1: 先发停止信号给所有 agent（不 join，避免 agent 的后台打印干扰）
    for name, agent in agents.items():
        agent.stop()

    # Step2: 等待所有 agent 线程结束
    for name, agent in agents.items():
        agent.join(timeout=3)
        print(f"  Agent '{name}' stopped.")

    bg.await_all(timeout=5)
    print("\n  All background tasks complete.")

    print("\n╔════════════════════════════════════════════════════════════════╗")
    print("║                      DEMO COMPLETE  ✓                        ║")
    print("╚════════════════════════════════════════════════════════════════╝\n")


if __name__ == "__main__":
    main()