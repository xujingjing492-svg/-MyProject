#!/usr/bin/env python3
"""
chat.py — 企业智能服务中台 交互式对话入口
==========================================
运行方式：python chat.py

支持的问题示例：
  - 我想申请5天年假，流程是什么？
  - 差旅报销的标准和审批流程是什么？
  - 会议室B3-204怎么走？
  - 这笔8000元的设备采购是否符合公司政策？
  - 员工入职流程是什么？
  - 出差住宿标准是多少？

输入 exit 或 quit 退出
"""

import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load_config() -> dict:
    with open(ROOT / "config.json", encoding="utf-8") as f:
        return json.load(f)


def bootstrap():
    """初始化所有组件"""
    cfg = load_config()

    from core import MessageBus, ContextManager, TaskManager, BackgroundExecutor, TeamProtocol
    from llm import EnterpriseLLM
    from agents import HRAgent, PolicyAgent, NavigationAgent, FinanceAgent
    from tools import PolicyAPI, MapAPI
    from skill import SkillRegistry
    from planner.planner_agent import PlannerAgent
    from orchestrator.agent_router import AgentRouter

    # RAG（可选）
    rag_engine = None
    try:
        from rag.rag_engine import RAGEngine
        rag_engine = RAGEngine()
        if rag_engine.is_available():
            print("  [chat] RAG: ✓ 已连接知识库")
        else:
            print("  [chat] RAG: ✗ 知识库未就绪，将使用通用回答")
    except Exception as e:
        print(f"  [chat] RAG: ✗ 不可用 ({e})")

    # 基础组件
    bus   = MessageBus(str(ROOT / cfg["inbox_dir"]))
    ctx   = ContextManager(str(ROOT / cfg["task_dir"]), str(ROOT / cfg["inbox_dir"]))
    tm    = TaskManager(str(ROOT / cfg["task_dir"]))
    bg    = BackgroundExecutor(bus, tm, max_workers=cfg.get("background_max_workers", 4))
    proto = TeamProtocol(cfg["agents"], str(ROOT / "data" / "protocols"))
    llm   = EnterpriseLLM()

    print(f"  [chat] LLM: {llm.provider} / {llm.model or 'default'}")

    # 工具
    policy_api = PolicyAPI()
    map_api    = MapAPI()
    skills     = SkillRegistry(str(ROOT / cfg["skill_dir"]))

    # Agents
    tick   = cfg.get("agent_tick_interval", 0.5)
    agents = {
        "hr": HRAgent(
            "hr", bus, ctx, tm, bg, proto, llm, skills,
            tools={}, tick_interval=tick,
        ),
        "policy": PolicyAgent(
            "policy", bus, ctx, tm, bg, proto, llm, skills,
            tools={"policy": policy_api}, tick_interval=tick,
        ),
        "navigation": NavigationAgent(
            "navigation", bus, ctx, tm, bg, proto, llm, skills,
            tools={"map": map_api}, tick_interval=tick,
        ),
        "finance": FinanceAgent(
            "finance", bus, ctx, tm, bg, proto, llm, skills,
            tools={"policy": policy_api}, tick_interval=tick,
        ),
    }

    planner = PlannerAgent(llm=llm)
    router  = AgentRouter(planner=planner, agents=agents, rag_engine=rag_engine)

    # 启动所有 Agent
    for agent in agents.values():
        agent.start()

    return agents, router, bg


def main():
    print("╔════════════════════════════════════════════════════════════════╗")
    print("║         企业智能服务中台  —  交互式对话                        ║")
    print("╚════════════════════════════════════════════════════════════════╝")
    print()
    print("正在初始化系统...")

    try:
        agents, router, bg = bootstrap()
    except Exception as e:
        print(f"初始化失败: {e}")
        sys.exit(1)

    print()
    print("系统就绪！可以开始提问了。")
    print("支持问题类型：假期申请 | 报销审批 | 导航指引 | 采购合规 | 员工政策")
    print("输入 exit 退出\n")
    print("─" * 60)

    session_id = "user_interactive"

    while True:
        try:
            # 获取用户输入
            user_input = input("\n你: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n\n再见！")
            break

        if not user_input:
            continue

        if user_input.lower() in ("exit", "quit", "退出", "q"):
            print("再见！")
            break

        print()

        # 发送给 Router 处理
        try:
            router.handle_query(user_input, sender=session_id)
        except Exception as e:
            print(f"  处理出错: {e}")
            continue

        # 等待 Agent 处理并收集回复
        import time
        time.sleep(3)  # 等待 Agent 异步处理完成

        # 从各 Agent 的 inbox 收集回复
        response_found = False
        for agent_name, agent in agents.items():
            try:
                msgs = agent.message_bus.get_messages(agent_name) \
                    if hasattr(agent, 'message_bus') else []
            except Exception:
                msgs = []

            # 找最新的 query_response
            responses = [m for m in msgs
                        if m.get("type") == "query_response"
                        and m.get("from") != "router"]

            if responses:
                latest = responses[-1]
                payload = latest.get("payload", {})
                response_text = (
                    payload.get("response")
                    or payload.get("route")
                    or payload.get("location")
                    or str(payload)
                )
                if response_text and not response_found:
                    print(f"\nAgent [{agent_name}] 回复:")
                    print("─" * 40)
                    if isinstance(response_text, str):
                        print(response_text[:800])
                    else:
                        print(json.dumps(response_text, ensure_ascii=False, indent=2))
                    print("─" * 40)
                    response_found = True

        if not response_found:
            # 回退：显示路由决策说明
            print("  (Agent 正在处理中，请稍后查看日志输出)")

    # 关闭
    print("\n正在关闭系统...")
    for agent in agents.values():
        agent.stop()
    for agent in agents.values():
        agent.join(timeout=2)
    bg.await_all(timeout=3)
    print("系统已关闭。")


if __name__ == "__main__":
    main()