"""
RAGEngine  v4.0  — 直接用 urllib 操作 Qdrant，完全绕过 qdrant_store.py
=====================================================================
解决思路：
  - 不依赖 qdrant_store.py，直接在这里实现所有 Qdrant 操作
  - 用 urllib 标准库，绕过 httpx 502 bug
  - PUT /points（不带 ?wait=true）→ 写入
  - POST /points/query → 搜索
  - 支持维度自动验证
"""

import json
import urllib.request
import urllib.error
from pathlib import Path
from typing import List, Dict, Optional


def _load_config() -> dict:
    root = Path(__file__).resolve().parent.parent
    cfg_path = root / "config.json"
    if cfg_path.exists():
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


class RAGEngine:

    def __init__(self):
        self._available = False
        self.embedder   = None
        self._base_url  = ""
        self._collection = ""

        try:
            from .embedding_provider import EmbeddingProvider
            self.embedder = EmbeddingProvider()

            cfg = _load_config()
            qdrant_cfg = cfg.get("qdrant", {})
            host = qdrant_cfg.get("host", "localhost")
            port = qdrant_cfg.get("port", 6333)
            self._base_url   = f"http://{host}:{port}"
            self._collection = qdrant_cfg.get("collection", "enterprise_knowledge")
            self._dim        = self.embedder.get_vector_dim()

            # 验证连接
            self._get("/collections")

            # 验证维度
            self._verify_dim()

            self._available = True

        except Exception as e:
            print(f"  [rag] RAGEngine init failed: {e}")

    # ═══════════════════════════════════════════════════════════
    # urllib 基础请求
    # ═══════════════════════════════════════════════════════════

    def _request(self, method: str, path: str, body=None) -> dict:
        url  = self._base_url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def _get(self, path):
        return self._request("GET", path)

    def _put(self, path, body=None):
        return self._request("PUT", path, body)

    def _post(self, path, body=None):
        return self._request("POST", path, body)

    # ═══════════════════════════════════════════════════════════
    # 维度验证
    # ═══════════════════════════════════════════════════════════

    def _verify_dim(self):
        try:
            info = self._get(f"/collections/{self._collection}")
            cfg  = info.get("result", {}).get("config", {})
            size = cfg.get("params", {}).get("vectors", {}).get("size")
            if size and size != self._dim:
                print(f"  [rag] WARNING: dim mismatch! collection={size}, embedder={self._dim}")
                print(f"  [rag] Run: python -m rag.rebuild_index")
                self._available = False
                return
            print(f"  [rag] Vector dim verified: {self._dim} ✓")
        except Exception:
            pass

    # ═══════════════════════════════════════════════════════════
    # 主要接口
    # ═══════════════════════════════════════════════════════════

    def search(self, query: str, top_k: int = 3) -> List[Dict]:
        """检索与 query 最相关的文档片段"""
        if not self._available or not self.embedder:
            return []
        try:
            vector = self.embedder.embed(query)

            result = self._post(
                f"/collections/{self._collection}/points/query",
                {
                    "query":        vector,
                    "limit":        top_k,
                    "with_payload": True,
                }
            )
            hits = result.get("result", {}).get("points", [])
            return [
                {
                    "score":  h["score"],
                    "text":   h["payload"].get("text", ""),
                    "source": h["payload"].get("source", "unknown"),
                }
                for h in hits
            ]
        except Exception as e:
            print(f"  [rag] search error: {e}")
            return []

    def is_available(self) -> bool:
        return self._available