"""
app.py — 企业智能服务中台 Streamlit 聊天界面
=============================================
运行方式：
    pip install streamlit
    streamlit run app.py

功能：
  - 实时对话界面
  - 显示 Planner 路由决策（路由到哪个 Agent、置信度）
  - 显示 Agent 回复内容
  - 侧边栏系统状态监控
  - 对话历史持久化（单次会话）
"""

import sys
import json
import time
import threading
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ═══════════════════════════════════════════════════════════════
# 页面配置
# ═══════════════════════════════════════════════════════════════

st.set_page_config(
    page_title="企业智能服务中台",
    page_icon="🏢",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ═══════════════════════════════════════════════════════════════
# 样式
# ═══════════════════════════════════════════════════════════════

st.markdown("""
<style>
/* 主容器 */
.main { padding-top: 1rem; }

/* 路由决策卡片 */
.route-card {
    background: #f0f7ff;
    border-left: 4px solid #1976d2;
    border-radius: 6px;
    padding: 10px 14px;
    margin: 6px 0;
    font-size: 13px;
}
.route-card b { color: #1976d2; }

/* Agent 标签 */
.agent-badge {
    display: inline-block;
    padding: 2px 10px;
    border-radius: 12px;
    font-size: 12px;
    font-weight: 600;
    margin-right: 4px;
}
.badge-hr       { background:#e3f2fd; color:#1565c0; }
.badge-finance  { background:#e8f5e9; color:#2e7d32; }
.badge-policy   { background:#fff3e0; color:#e65100; }
.badge-navigation { background:#f3e5f5; color:#6a1b9a; }

/* 系统状态 */
.status-ok  { color: #2e7d32; font-weight: 600; }
.status-err { color: #c62828; font-weight: 600; }

/* 消息气泡微调 */
.stChatMessage { border-radius: 10px; }
</style>
""", unsafe_allow_html=True)

# ═══════════════════════════════════════════════════════════════
# Agent 颜色配置
# ═══════════════════════════════════════════════════════════════

AGENT_CONFIG = {
    "hr":         {"icon": "👥", "label": "HR Agent",         "badge": "badge-hr"},
    "finance":    {"icon": "💰", "label": "财务 Agent",       "badge": "badge-finance"},
    "policy":     {"icon": "📋", "label": "政策 Agent",       "badge": "badge-policy"},
    "navigation": {"icon": "🗺️", "label": "导航 Agent",      "badge": "badge-navigation"},
    "planner":    {"icon": "🧠", "label": "Planner",          "badge": "badge-hr"},
}

QUICK_QUESTIONS = [
    "我想申请5天年假，流程是什么？",
    "差旅报销的标准和审批流程？",
    "会议室B3-204怎么走？",
    "8000元设备采购是否符合公司政策？",
    "员工入职第一天需要准备什么？",
    "出差住宿标准是多少？",
]

# ═══════════════════════════════════════════════════════════════
# 系统初始化（使用 st.session_state 保证只初始化一次）
# ═══════════════════════════════════════════════════════════════

@st.cache_resource(show_spinner="正在启动企业智能服务中台...")
def init_system():
    """初始化所有组件，缓存到整个 session 生命周期"""
    try:
        with open(ROOT / "config.json", encoding="utf-8") as f:
            cfg = json.load(f)

        from core import (MessageBus, ContextManager, TaskManager,
                          BackgroundExecutor, TeamProtocol)
        from llm import EnterpriseLLM
        from agents import HRAgent, PolicyAgent, NavigationAgent, FinanceAgent
        from tools import PolicyAPI, MapAPI
        from skill import SkillRegistry
        from planner.planner_agent import PlannerAgent
        from orchestrator.agent_router import AgentRouter

        # RAG
        rag_engine  = None
        rag_status  = "❌ 未连接"
        try:
            from rag.rag_engine import RAGEngine
            rag_engine = RAGEngine()
            if rag_engine.is_available():
                rag_status = "✅ 已连接"
        except Exception as e:
            rag_status = f"❌ {str(e)[:40]}"

        # 基础组件
        bus   = MessageBus(str(ROOT / cfg["inbox_dir"]))
        ctx   = ContextManager(
                    str(ROOT / cfg["task_dir"]),
                    str(ROOT / cfg["inbox_dir"]))
        tm    = TaskManager(str(ROOT / cfg["task_dir"]))
        bg    = BackgroundExecutor(
                    bus, tm,
                    max_workers=cfg.get("background_max_workers", 4))
        proto = TeamProtocol(
                    cfg["agents"],
                    str(ROOT / "data" / "protocols"))
        llm   = EnterpriseLLM()

        # 工具
        policy_api = PolicyAPI()
        map_api    = MapAPI()
        skills     = SkillRegistry(str(ROOT / cfg["skill_dir"]))

        # Agents
        tick   = cfg.get("agent_tick_interval", 0.5)
        agents = {
            "hr": HRAgent(
                "hr", bus, ctx, tm, bg, proto, llm, skills,
                tools={}, tick_interval=tick),
            "policy": PolicyAgent(
                "policy", bus, ctx, tm, bg, proto, llm, skills,
                tools={"policy": policy_api}, tick_interval=tick),
            "navigation": NavigationAgent(
                "navigation", bus, ctx, tm, bg, proto, llm, skills,
                tools={"map": map_api}, tick_interval=tick),
            "finance": FinanceAgent(
                "finance", bus, ctx, tm, bg, proto, llm, skills,
                tools={"policy": policy_api}, tick_interval=tick),
        }

        planner = PlannerAgent(llm=llm)
        router  = AgentRouter(
                    planner=planner,
                    agents=agents,
                    rag_engine=rag_engine)

        # 启动所有 Agent 线程
        for agent in agents.values():
            agent.start()

        return {
            "ok":         True,
            "agents":     agents,
            "router":     router,
            "planner":    planner,
            "llm":        llm,
            "bus":        bus,
            "bg":         bg,
            "rag_status": rag_status,
            "llm_info":   f"{llm.provider} / {llm.model or 'default'}",
        }

    except Exception as e:
        return {"ok": False, "error": str(e)}


# ═══════════════════════════════════════════════════════════════
# Session State 初始化
# ═══════════════════════════════════════════════════════════════

if "messages" not in st.session_state:
    st.session_state.messages = []   # [{role, content, meta}]

if "session_id" not in st.session_state:
    import uuid
    st.session_state.session_id = f"user_{uuid.uuid4().hex[:6]}"

# ═══════════════════════════════════════════════════════════════
# 侧边栏
# ═══════════════════════════════════════════════════════════════

with st.sidebar:
    st.markdown("## 🏢 企业智能服务中台")
    st.markdown("---")

    # 系统状态
    system = init_system()
    if system["ok"]:
        st.markdown("### 系统状态")
        st.markdown(f'<p class="status-ok">● 运行中</p>', unsafe_allow_html=True)
        st.markdown(f"**LLM：** `{system['llm_info']}`")
        st.markdown(f"**RAG：** {system['rag_status']}")

        st.markdown("### 已激活 Agent")
        for name, cfg_a in AGENT_CONFIG.items():
            if name in system["agents"]:
                st.markdown(
                    f'<span class="agent-badge {cfg_a["badge"]}">'
                    f'{cfg_a["icon"]} {cfg_a["label"]}</span>',
                    unsafe_allow_html=True
                )
        st.markdown("")

        # LLM 调用统计
        llm_calls = len(system["llm"].get_logs())
        st.metric("LLM 调用次数", llm_calls)

    else:
        st.markdown(f'<p class="status-err">● 初始化失败</p>', unsafe_allow_html=True)
        st.error(system.get("error", "未知错误"))

    st.markdown("---")

    # 快捷问题
    st.markdown("### 💬 快捷提问")
    for q in QUICK_QUESTIONS:
        if st.button(q, key=f"quick_{q}", use_container_width=True):
            st.session_state["pending_input"] = q

    st.markdown("---")

    # 清空对话
    if st.button("🗑️ 清空对话记录", use_container_width=True):
        st.session_state.messages = []
        if system["ok"]:
            system["router"].clear_history(st.session_state.session_id)
        st.rerun()

# ═══════════════════════════════════════════════════════════════
# 主界面
# ═══════════════════════════════════════════════════════════════

st.markdown("## 💬 企业智能助手")
st.markdown("基于 Multi-Agent 协同架构，覆盖 **HR · 财务 · 政策 · 导航** 四大服务领域")
st.markdown("---")

# 渲染历史消息
for msg in st.session_state.messages:
    role    = msg["role"]
    content = msg["content"]
    meta    = msg.get("meta", {})

    if role == "user":
        with st.chat_message("user", avatar="👤"):
            st.markdown(content)

    elif role == "assistant":
        agent_name = meta.get("agent", "assistant")
        cfg_a      = AGENT_CONFIG.get(agent_name, {"icon": "🤖", "label": "Assistant"})

        with st.chat_message("assistant", avatar=cfg_a["icon"]):
            # 路由信息卡片
            if "decision" in meta:
                d = meta["decision"]
                secondary = (
                    f" + {', '.join(d.get('secondary_agents', []))}"
                    if d.get("secondary_agents") else ""
                )
                confidence = int(d.get("confidence", 1.0) * 100)
                st.markdown(
                    f'<div class="route-card">'
                    f'🧠 <b>路由决策</b>：转交 <b>[{d.get("target_agent","?")}]</b>{secondary}'
                    f'&nbsp;&nbsp;|&nbsp;&nbsp;置信度 <b>{confidence}%</b>'
                    f'&nbsp;&nbsp;|&nbsp;&nbsp;类型 <b>{d.get("task_type","query")}</b>'
                    f'<br>📝 {d.get("reason","")}'
                    f'</div>',
                    unsafe_allow_html=True
                )

            # 回复内容
            st.markdown(f"**{cfg_a['icon']} {cfg_a['label']}**")
            st.markdown(content)

    elif role == "system":
        with st.chat_message("assistant", avatar="⚙️"):
            st.info(content)


# ═══════════════════════════════════════════════════════════════
# 消息处理函数
# ═══════════════════════════════════════════════════════════════

def process_query(user_input: str):
    """处理用户输入，调用 Agent 系统，返回回复"""
    if not system["ok"]:
        return [{"agent": "system", "content": "系统未初始化，请检查配置。", "decision": None}]

    router  = system["router"]
    agents  = system["agents"]
    bus     = system["bus"]

    # 记录提问前各 Agent 的消息数（用于判断新消息）
    inbox_before = {}
    for name in agents:
        try:
            # 兼容 get_messages / read_inbox 两种接口名
            if hasattr(bus, 'get_messages'):
                msgs = bus.get_messages(name)
            else:
                msgs = bus.read_inbox(name)
            inbox_before[name] = len(msgs) if msgs else 0
        except Exception:
            inbox_before[name] = 0

    # 获取路由决策（先单独调用 planner，用于展示）
    decision_info = None
    try:
        from planner.prompt_templates import PLANNER_PROMPT
        planner  = system["planner"]
        history  = router._get_history(st.session_state.session_id)
        decision = planner.plan(user_input, history=history)
        decision_info = decision.model_dump()
    except Exception as e:
        decision_info = {"target_agent": "unknown", "reason": str(e), "confidence": 0.0}

    # 发送给 Router 处理
    try:
        router.handle_query(user_input, sender=st.session_state.session_id)
    except Exception as e:
        return [{"agent": "system",
                 "content": f"处理出错：{e}",
                 "decision": decision_info}]

    # 轮询等待 Agent 回复（最多等 30 秒，每秒检查一次）
    results     = []
    max_wait    = 30
    target_agent = decision_info.get("target_agent", "") if decision_info else ""

    for _ in range(max_wait):
        time.sleep(1)

        for agent_name, agent in agents.items():
            try:
                if hasattr(bus, 'get_messages'):
                    msgs = bus.get_messages(agent_name)
                else:
                    msgs = bus.read_inbox(agent_name)
                new_msgs = msgs[inbox_before.get(agent_name, 0):] if msgs else []
                responses = [
                    m for m in new_msgs
                    if m.get("type") == "query_response"
                ]
            except Exception:
                responses = []

            for resp in responses:
                payload = resp.get("payload", {})
                content_val = (
                    payload.get("response")
                    or payload.get("route")
                    or payload.get("location")
                )
                if content_val:
                    if isinstance(content_val, dict):
                        content_val = json.dumps(content_val, ensure_ascii=False, indent=2)
                    # 去重：同一条内容不重复添加
                    existing = [r["content"] for r in results]
                    if str(content_val) not in existing:
                        results.append({
                            "agent":    agent_name,
                            "content":  str(content_val),
                            "decision": decision_info,
                        })

        # 收到目标 Agent 的回复就停止等待
        if results and any(r["agent"] == target_agent for r in results):
            break
        # 收到任意回复也可以停止
        if results:
            break

    # 超时兜底
    if not results and decision_info:
        target      = decision_info.get("target_agent", "?")
        target_label = AGENT_CONFIG.get(target, {}).get("label", target)
        timeout_msg = (
            "⏳ **处理超时**\n\n"
            f"已将问题转交给 **{target_label}**，但 30 秒内未收到回复。\n\n"
            "**可能原因：**\n"
            "- Qwen API 网络延迟较高\n"
            "- RAG 检索耗时较长\n\n"
            "请稍后重试，或发送更具体的问题。"
        )
        results.append({
            "agent":    target,
            "content":  timeout_msg,
            "decision": decision_info,
        })

    return results


# ═══════════════════════════════════════════════════════════════
# 输入处理
# ═══════════════════════════════════════════════════════════════

# 处理快捷问题点击
pending = st.session_state.pop("pending_input", None)

# 聊天输入框
user_input = st.chat_input("请输入您的问题，例如：我想申请年假，流程是什么？")

# 合并两种输入来源
query = pending or user_input

if query and system["ok"]:
    # 显示用户消息
    st.session_state.messages.append({"role": "user", "content": query})
    with st.chat_message("user", avatar="👤"):
        st.markdown(query)

    # 处理并显示回复
    with st.chat_message("assistant", avatar="🧠"):
        with st.spinner("⏳ Agent 处理中，等待 Qwen 回复（最多 30 秒）..."):
            replies = process_query(query)

    for reply in replies:
        agent_name = reply["agent"]
        content    = reply["content"]
        decision   = reply.get("decision")
        cfg_a      = AGENT_CONFIG.get(agent_name, {"icon": "🤖", "label": "Assistant"})

        with st.chat_message("assistant", avatar=cfg_a["icon"]):
            # 路由决策卡片
            if decision:
                secondary = (
                    f" + {', '.join(decision.get('secondary_agents', []))}"
                    if decision.get("secondary_agents") else ""
                )
                confidence = int(decision.get("confidence", 1.0) * 100)
                st.markdown(
                    f'<div class="route-card">'
                    f'🧠 <b>路由决策</b>：转交 <b>[{decision.get("target_agent","?")}]</b>{secondary}'
                    f'&nbsp;&nbsp;|&nbsp;&nbsp;置信度 <b>{confidence}%</b>'
                    f'&nbsp;&nbsp;|&nbsp;&nbsp;类型 <b>{decision.get("task_type","query")}</b>'
                    f'<br>📝 {decision.get("reason","")}'
                    f'</div>',
                    unsafe_allow_html=True
                )
            st.markdown(f"**{cfg_a['icon']} {cfg_a['label']}**")
            st.markdown(content)

        # 保存到历史
        st.session_state.messages.append({
            "role":    "assistant",
            "content": content,
            "meta":    {"agent": agent_name, "decision": decision},
        })

    st.rerun()

elif query and not system["ok"]:
    st.error("系统初始化失败，无法处理请求。请检查配置文件和依赖。")

# ═══════════════════════════════════════════════════════════════
# 底部说明
# ═══════════════════════════════════════════════════════════════

if not st.session_state.messages:
    st.markdown("---")
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.markdown("### 👥 HR 服务")
        st.markdown("- 年假/请假申请\n- 入职离职流程\n- 考勤与工时\n- 薪酬福利查询")
    with col2:
        st.markdown("### 💰 财务服务")
        st.markdown("- 差旅报销标准\n- 费用审批流程\n- 预算查询\n- 发票要求")
    with col3:
        st.markdown("### 📋 政策服务")
        st.markdown("- 合规性审查\n- 采购政策\n- 行为准则\n- 风险评估")
    with col4:
        st.markdown("### 🗺️ 导航服务")
        st.markdown("- 会议室导航\n- 园区路线规划\n- 办公区域查找\n- 差旅路线")


# 修复 app.py：把 route 字典格式化成可读文字
old_collect = '''            for resp in responses:
                payload = resp.get("payload", {})
                content_val = (
                    payload.get("response")
                    or payload.get("route")
                    or payload.get("location")
                )
                if content_val:
                    if isinstance(content_val, dict):
                        content_val = json.dumps(content_val, ensure_ascii=False, indent=2)
                    # 去重：同一条内容不重复添加
                    existing = [r["content"] for r in results]
                    if str(content_val) not in existing:
                        results.append({
                            "agent":    agent_name,
                            "content":  str(content_val),
                            "decision": decision_info,
                        })'''

new_collect = '''            for resp in responses:
                payload     = resp.get("payload", {})
                raw_content = (
                    payload.get("response")
                    or payload.get("route")
                    or payload.get("location")
                )
                if raw_content:
                    content_val = _format_agent_response(raw_content, agent_name)
                    existing = [r["content"] for r in results]
                    if content_val not in existing:
                        results.append({
                            "agent":    agent_name,
                            "content":  content_val,
                            "decision": decision_info,
                        })'''

if old_collect in content:
    content = content.replace(old_collect, new_collect)
    print("collect: SUCCESS")
else:
    print("collect: NOT FOUND")

# 在 process_query 函数前插入格式化函数
old_func_def = "def process_query(user_input: str):"

new_format_func = '''def _format_agent_response(raw, agent_name: str) -> str:
    """把 Agent 返回的 dict/str 格式化为用户友好的 Markdown 文字"""
    if isinstance(raw, str):
        return raw

    if not isinstance(raw, dict):
        return str(raw)

    # 导航路线格式化
    if "route" in raw and isinstance(raw["route"], dict):
        r       = raw["route"]
        origin  = raw.get("origin", {})
        dest    = raw.get("destination", {})

        orig_name = (origin.get("name") or origin.get("address") or "出发地") if isinstance(origin, dict) else str(origin)
        dest_name = (dest.get("name")   or dest.get("address")   or "目的地") if isinstance(dest,   dict) else str(dest)

        # 清理 "current location" 显示
        if orig_name in ("current location", "current_location"):
            orig_name = "当前位置"

        lines = [f"**🗺️ 路线规划**", f""]
        lines.append(f"📍 **出发地：** {orig_name}")
        lines.append(f"🏁 **目的地：** {dest_name}")
        lines.append(f"")

        dist = r.get("distance_km", "")
        mins = r.get("duration_min", "")
        mode_map = {"walking": "🚶 步行", "driving": "🚗 驾车", "transit": "🚌 公交"}
        mode_str = mode_map.get(r.get("mode", "walking"), "步行")

        if dist and mins:
            lines.append(f"⏱️ **预计时间：** {mins} 分钟 | **距离：** {dist} 公里 | **方式：** {mode_str}")
            lines.append(f"")

        steps = r.get("steps", [])
        if steps:
            lines.append(f"**导航步骤：**")
            for i, step in enumerate(steps, 1):
                lines.append(f"{i}. {step}")
            lines.append(f"")

        note = r.get("note", "")
        if note:
            lines.append(f"> ⚠️ {note}")

        source = raw.get("source", "")
        if source == "mock":
            lines.append(f"")
            lines.append(f"> 💡 当前为估算数据。在 `config.json` 的 `tools.map_api.api_key` 填入**高德地图 Key** 可获得真实导航路线。")

        return "\\n".join(lines)

    # 地理编码格式化
    if "location" in raw and isinstance(raw["location"], dict):
        loc = raw["location"]
        addr = loc.get("address", "")
        lng  = loc.get("lng", "")
        lat  = loc.get("lat", "")
        lines = [f"**📍 位置信息**", f""]
        if addr:
            lines.append(f"**地址：** {addr}")
        if lng and lat:
            lines.append(f"**坐标：** {lng}, {lat}")
        return "\\n".join(lines)

    # 通用 dict：转为可读格式
    return json.dumps(raw, ensure_ascii=False, indent=2)


def process_query(user_input: str):'''

if old_func_def in content:
    content = content.replace(
        "def process_query(user_input: str):",
        new_format_func
    )
    print("format_func: SUCCESS")
else:
    print("format_func: NOT FOUND")

with open('/mnt/user-data/outputs/app.py', 'w', encoding='utf-8') as f:
    f.write(content)

# 语法检查
import ast, py_compile, tempfile, shutil
tmp = tempfile.mktemp(suffix='.py')
shutil.copy('/mnt/user-data/outputs/app.py', tmp)
try:
    ast.parse(open(tmp).read())
    print("语法检查: ✓")
except SyntaxError as e:
    print(f"语法错误 line {e.lineno}: {e.msg}")