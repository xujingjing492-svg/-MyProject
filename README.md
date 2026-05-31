# Enterprise Multi-Agent System v2.0

企业级多智能体协作系统 — 基于 Python 的多 Agent 协同框架，模拟企业内 HR、财务、政策合规、出行导航四个专业智能体的协作流程。

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green)](./LICENSE)

## 项目简介

Enterprise Multi-Agent System 是一个**演示性质**的多智能体协同系统，通过消息总线（MessageBus）连接 4 个专业 Agent 线程，完整展示：

- 大模型驱动的任务路由与分发
- RAG（检索增强生成）政策合规审查
- 投票机制下的团队审批协议
- 后台异步任务执行与 DAG 依赖解锁
- 三层上下文压缩降低 LLM Token 消耗
- MCP 工具层（企业政策查询 + 高德地图出行规划）

项目设计目标是作为**教学演示**和**快速原型**，所有外部服务都有 Mock 降级模式，可离线运行。

## 系统架构

```
User Query
    │
    ▼
┌──────────────────────────────────────────────────────────────────┐
│                    Orchestrator Layer (编排层)                     │
│  ┌─────────────────────┐    ┌─────────────────────┐              │
│  │    AgentRouter      │───▶│    PlannerAgent      │              │
│  │  查询分发与多轮对话   │    │  LLM路由决策 + 解释    │              │
│  └─────────────────────┘    └─────────────────────┘              │
└──────────────────────────────────────────────────────────────────┘
    │
    ▼  分发到目标 Agent(s)
┌──────────────────────────────────────────────────────────────────┐
│                     Agent Layer (智能体层)                         │
│  ┌──────────┐  ┌──────────┐  ┌──────────────┐  ┌──────────────┐ │
│  │ HRAgent  │  │FinanceAg.│  │ PolicyAgent  │  │NavigationAg. │ │
│  │ 入职/薪酬 │  │ 报销/预算 │  │ RAG合规审查   │  │ 路线/定位     │ │
│  └──────────┘  └──────────┘  └──────────────┘  └──────────────┘ │
│       │              │              │                │           │
│       └──────────────┴──────────────┴────────────────┘           │
│                          │  消息总线                              │
└──────────────────────────────────────────────────────────────────┘
    │
    ▼
┌──────────────────────────────────────────────────────────────────┐
│                    Core Infrastructure (核心基础设施)               │
│  ┌────────────┐ ┌──────────────┐ ┌────────────┐ ┌─────────────┐ │
│  │ MessageBus │ │ContextManager│ │TaskManager │ │TeamProtocol │ │
│  │ JSONL 消息  │ │  3层上下文压缩 │ │ DAG 任务管理│ │ FSM 投票协议  │ │
│  └────────────┘ └──────────────┘ └────────────┘ └─────────────┘ │
│  ┌──────────────────────────────────────────────────────────────┐│
│  │              BackgroundExecutor (线程池异步执行)                ││
│  └──────────────────────────────────────────────────────────────┘│
└──────────────────────────────────────────────────────────────────┘
    │
    ▼
┌──────────────────────────────────────────────────────────────────┐
│                   External Integration (外部集成)                  │
│  ┌──────────┐ ┌───────────┐ ┌──────────┐ ┌──────────┐           │
│  │ LLM 引擎 │ │ RAG 引擎   │ │ 政策API  │ │ 地图API  │           │
│  │ 多Provider│ │ Qdrant+嵌入│ │ 本地+联网 │ │ 高德API  │           │
│  └──────────┘ └───────────┘ └──────────┘ └──────────┘           │
└──────────────────────────────────────────────────────────────────┘
```

## 核心特性

### 多智能体协同
- **HRAgent**: 入职流程管理、薪酬计划发起、团队投票
- **FinanceAgent**: 报销政策解答、预算审批、后台薪酬计算
- **PolicyAgent**: 基于 RAG 的企业政策合规审查，LLM 决策输出 `APPROVED/REJECTED`
- **NavigationAgent**: LLM 意图提取 + 高德地图 API 路线规划

### 基础设施
| 模块 | 功能 |
|------|------|
| **MessageBus** | 基于 JSONL 文件的多 Agent 消息队列，线程安全 |
| **ContextManager** | 3 层上下文压缩：完整 → 摘要窗口 → 关键事实 |
| **TaskManager** | JSON 持久化任务管理，DAG 依赖自动解锁 |
| **BackgroundExecutor** | 信号量限流的线程池异步执行器 |
| **TeamProtocol** | FSM 状态机驱动的全员投票审批/关停协议 |

### LLM & RAG
- **EnterpriseLLM**: 多 Provider 统一接口（Qwen / DeepSeek / OpenAI / Anthropic / Mock）
- **RAGEngine**: Qdrant 向量检索 + 多后端 Embedding（DashScope / OpenAI / 本地 Sentence Transformers）
- **EmbeddingProvider**: 自动降级链，任一后端不可用时自动切换

### 工具层 (MCP)
- **PolicyAPI**: 本地政策库查询 + Tavily 联网搜索（可选）
- **MapAPI**: 高德地图地理编码 + 驾车/步行/公交路线规划 + Mock 降级

## 快速开始

### 环境要求

- Python 3.11+
- （可选）Docker — 用于运行 Qdrant 向量数据库
- （可选）各 LLM Provider 的 API Key

### 安装

```bash
# 1. 克隆仓库
git clone https://github.com/your-username/enterprise_multi_agent.git
cd enterprise_multi_agent

# 2. 安装依赖
pip install -r requirements.txt

# 3. （可选）启动 Qdrant 用于 RAG
docker run -d -p 6333:6333 qdrant/qdrant

# 4. （可选）构建知识库索引
python -m rag.build_index

# 5. 运行演示
python main.py
```

### 最简运行（无需外部服务）

修改 `config.json` 中 `llm.provider` 为 `mock`，系统将以 Mock 模式运行，无需任何 API Key 或外部服务：

```json
"llm": {
    "provider": "mock",
    ...
}
```

## 项目结构

```
enterprise_multi_agent/
├── main.py                      # 入口：完整端到端演示
├── llm.py                       # EnterpriseLLM 多 Provider 引擎
├── config.json                  # 全局配置（API Keys 等）
│
├── core/                        # 核心基础设施
│   ├── message_bus.py           # JSONL 消息总线
│   ├── context_manager.py       # 3 层上下文压缩
│   ├── task_manager.py          # DAG 任务管理
│   ├── background_executor.py   # 线程池异步执行
│   └── team_protocol.py         # 投票审批协议
│
├── agents/                      # 专业智能体
│   ├── base_agent.py            # 线程 Agent 基类
│   ├── hr_agent.py              # HR 智能体
│   ├── finance_agent.py         # 财务智能体
│   ├── policy_agent.py          # 政策合规智能体
│   └── navigation_agent.py      # 出行导航智能体
│
├── planner/                     # 路由决策层
│   ├── planner_agent.py         # LLM 路由决策器
│   ├── decision_schema.py       # Pydantic 决策 Schema
│   └── prompt_templates.py      # Prompt 模板
│
├── orchestrator/                # 编排层
│   └── agent_router.py          # 查询分发 + 多轮对话
│
├── rag/                         # RAG 检索增强
│   ├── rag_engine.py            # Qdrant REST 客户端
│   ├── embedding_provider.py    # 多后端 Embedding
│   ├── chunker.py               # 文本分块器
│   ├── build_index.py           # 构建向量索引
│   └── rebuild_index.py         # 重建索引
│
├── tools/                       # MCP 工具层
│   ├── policy_api.py            # 政策查询 + 联网搜索
│   └── map_api.py               # 高德地图 API
│
├── skill/                       # 技能知识库
│   ├── skill_index.py           # 技能注册与检索
│   └── skills/                  # Markdown 技能文档
│       ├── onboarding.md
│       ├── expense_policy.md
│       └── navigation_guide.md
│
├── data/                        # 运行时数据
│   ├── policies/                # 企业政策文档 (.txt)
│   │   ├── 员工手册.txt
│   │   ├── 差旅规定.txt
│   │   ├── 报销政策.txt
│   │   └── 采购报销流程.txt
│   ├── inboxes/                 # Agent 收件箱（运行时）
│   ├── tasks/                   # 任务持久化（运行时）
│   └── protocols/               # 审批记录（运行时）
│
└── requirements.txt             # Python 依赖
```

## 配置说明

### config.json 主要配置项

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `agents` | 启用的 Agent 列表 | `["hr", "policy", "navigation", "finance"]` |
| `llm.provider` | LLM Provider | `qwen` |
| `llm.model` | 模型名称 | `qwen-max` |
| `llm.api_key` | LLM API Key | - |
| `qdrant.host` | Qdrant 地址 | `localhost` |
| `qdrant.port` | Qdrant 端口 | `6333` |
| `embedding.provider` | Embedding 后端 | `dashscope` |
| `tools.map_api.api_key` | 高德地图 Key | - |
| `agent_tick_interval` | Agent 轮询间隔（秒） | `0.5` |
| `background_max_workers` | 后台线程池大小 | `4` |

### LLM Provider 切换

在 `config.json` 中的 `_llm_presets` 提供了预设配置，将对应 provider 的配置复制到 `llm` 字段即可：

- **mock** — 离线模式，无需 API Key
- **qwen** — 阿里云通义千问（DashScope）
- **deepseek** — DeepSeek
- **openai** — OpenAI GPT
- **anthropic** — Anthropic Claude

## 演示流程

运行 `python main.py` 后，系统自动执行 10 个演示步骤：

1. **LLM 初始化** — 加载 EnterpriseLLM，显示 Provider 状态
2. **技能系统** — 加载 Skill 知识库（入职、报销、出行指南）
3. **MCP 工具层** — 测试 PolicyAPI 和 MapAPI 功能
4. **上下文压缩** — 演示 3 层压缩与 LLM 上下文格式化
5. **任务依赖** — 创建 DAG 任务链，验证阻塞/解锁机制
6. **后台执行** — 提交异步任务，验证结果回传
7. **多智能体通信** — 启动所有 Agent 线程，验证消息互通
8. **路由分发** — 通过 Planner + Router 将查询路由到目标 Agent
9. **计划审批** — 发起全员投票审批协议
10. **安全关停** — 投票通过后优雅关闭所有 Agent 线程

## 技术栈

- **语言**: Python 3.11+
- **数据验证**: Pydantic v2
- **向量数据库**: Qdrant（REST API）
- **LLM 引擎**: 统一接口支持 Qwen / DeepSeek / OpenAI / Anthropic
- **Embedding**: DashScope / OpenAI / SentenceTransformers
- **地图服务**: 高德地图 Web API
- **并发模型**: 每 Agent 独立 daemon 线程 + 线程池后台执行

## License

MIT License — 详见 [LICENSE](./LICENSE) 文件。

## 注意事项

> **安全提醒**: `config.json` 包含 API Key，已在 `.gitignore` 中排除。请使用 `config.example.json` 作为配置模板，不要将真实 API Key 提交到公开仓库。
