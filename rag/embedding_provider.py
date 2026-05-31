"""
EmbeddingProvider  v3.0
========================
支持的 Backend（按优先级自动选择）：
  1. DashScope text-embedding-v3（阿里云，你已有 key，无需额外安装包）
  2. sentence-transformers（本地免费，需要兼容的 torch 版本）
  3. OpenAI text-embedding-3-small（需要专用 OPENAI_API_KEY）
  4. Mock 零向量（兜底，RAG 结果无意义但系统不崩溃）

配置方式（config.json 的 embedding 块）：
  DashScope: {"provider": "dashscope", "api_key": "你的key", "model": "text-embedding-v3"}
  本地:      {"provider": "local", "api_key": "", "model": "all-MiniLM-L6-v2"}
  OpenAI:    {"provider": "openai", "api_key": "sk-...", "model": "text-embedding-3-small"}
"""

import os
import json
import urllib.request
from pathlib import Path
from typing import List


def _load_embedding_config() -> dict:
    """从 config.json 读取 embedding 专属配置，不复用 llm 配置避免 key 混用"""
    root = Path(__file__).resolve().parent.parent
    config_path = root / "config.json"
    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            embedding_cfg = cfg.get("embedding", {})
            embedding_cfg["_llm_provider"] = cfg.get("llm", {}).get("provider", "mock")
            # 如果 embedding 没有配 api_key，且 llm 是 dashscope/qwen，可以复用
            if (not embedding_cfg.get("api_key")
                    and embedding_cfg.get("provider") == "dashscope"):
                embedding_cfg["api_key"] = cfg.get("llm", {}).get("api_key", "")
            return embedding_cfg
        except Exception:
            pass
    return {}


class EmbeddingProvider:
    """
    向量化提供器，根据 config.json 的 embedding.provider 字段选择后端。
    任何后端失败都自动降级到下一个，最终兜底为 mock 零向量。
    """

    DASHSCOPE_URL = "https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding"
    DASHSCOPE_DIM = 1536  # text-embedding-v3 默认维度

    def __init__(self):
        cfg = _load_embedding_config()
        provider = cfg.get("provider", "local")
        self._backend = None
        self._client  = None
        self._model   = None
        self._api_key = cfg.get("api_key", "")
        self.VECTOR_DIM = 1536

        # ── 按 config.json 指定的 provider 初始化 ────────────────
        if provider == "dashscope":
            self._init_dashscope(cfg)
        elif provider == "local":
            self._init_sentence_transformers(cfg)
        elif provider == "openai":
            self._init_openai(cfg)

        # ── 如果指定 provider 初始化失败，按优先级降级 ───────────
        if not self._backend:
            # 降级顺序：dashscope → local → mock
            if provider != "dashscope":
                self._init_dashscope(cfg)
            if not self._backend and provider != "local":
                self._init_sentence_transformers(cfg)
            if not self._backend:
                self._backend = "mock"
                print(f"  [embedding] Backend: mock (zero vectors) — RAG results will be meaningless")

    def _init_dashscope(self, cfg: dict):
        """初始化 DashScope Embedding（阿里云，复用 qwen key，无需额外安装）"""
        api_key = cfg.get("api_key") or os.environ.get("DASHSCOPE_API_KEY", "")
        if not api_key:
            return
        # 测试连通性：用标准库 urllib，无需安装额外包
        self._api_key = api_key
        self._model   = cfg.get("model", "text-embedding-v3")
        self.VECTOR_DIM = self.DASHSCOPE_DIM
        self._backend = "dashscope"
        print(f"  [embedding] Backend: DashScope {self._model}")

    def _init_sentence_transformers(self, cfg: dict):
        """初始化本地 sentence-transformers"""
        model_name = cfg.get("model", "all-MiniLM-L6-v2")
        try:
            from sentence_transformers import SentenceTransformer
            self._model   = SentenceTransformer(model_name)
            self.VECTOR_DIM = self._model.get_sentence_embedding_dimension()
            self._backend = "sentence_transformers"
            print(f"  [embedding] Backend: sentence-transformers ({model_name})")
        except Exception as e:
            print(f"  [embedding] sentence-transformers load failed: {str(e)[:80]}")

    def _init_openai(self, cfg: dict):
        """初始化 OpenAI Embedding"""
        llm_provider = cfg.get("_llm_provider", "mock")
        api_key = cfg.get("api_key") or os.environ.get("OPENAI_API_KEY", "")
        # 防止用 qwen/deepseek key 调 OpenAI
        if llm_provider in ("qwen", "deepseek", "anthropic") and not cfg.get("api_key"):
            return
        if not api_key:
            return
        try:
            from openai import OpenAI
            self._client  = OpenAI(api_key=api_key)
            self._backend = "openai"
            print(f"  [embedding] Backend: OpenAI text-embedding-3-small")
        except Exception as e:
            print(f"  [embedding] OpenAI init failed: {e}")

    # ═══════════════════════════════════════════════════════════
    # 主要接口
    # ═══════════════════════════════════════════════════════════

    def embed(self, text: str) -> List[float]:
        """将文本转为向量，失败时自动降级返回 mock 零向量"""
        try:
            if self._backend == "dashscope":
                return self._embed_dashscope(text)
            if self._backend == "sentence_transformers":
                return self._model.encode(text).tolist()
            if self._backend == "openai":
                resp = self._client.embeddings.create(
                    model="text-embedding-3-small", input=text)
                return resp.data[0].embedding
        except Exception as e:
            print(f"  [embedding] embed error: {str(e)[:80]}, returning mock vector")
        return [0.0] * self.VECTOR_DIM

    def _embed_dashscope(self, text: str) -> List[float]:
        """调用 DashScope Embedding API（纯标准库，无需额外安装）"""
        payload = json.dumps({
            "model": self._model,
            "input": {"texts": [text]},
            "parameters": {"text_type": "query"}
        }).encode("utf-8")

        req = urllib.request.Request(
            self.DASHSCOPE_URL,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
            }
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))

        # DashScope 返回格式：output.embeddings[0].embedding
        return result["output"]["embeddings"][0]["embedding"]

    def get_backend(self) -> str:
        return self._backend

    def get_vector_dim(self) -> int:
        return self.VECTOR_DIM