"""
QdrantStore  v5.0  — Qdrant 1.18 最终确认版
=============================================
根据 API 测试结果确认：
  - 字符串 UUID 和整数 id 都支持
  - /points/query 和 /points/search 都支持
  - 问题根源：?wait=true 导致 URL 解析异常 → 移除
  - 使用纯 urllib，绕过 httpx 502 bug
"""

import json
import urllib.request
import urllib.error
from pathlib import Path
from typing import List, Any


def _load_qdrant_config() -> dict:
    root = Path(__file__).resolve().parent.parent
    config_path = root / "config.json"
    if config_path.exists():
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                return json.load(f).get("qdrant", {})
        except Exception:
            pass
    return {}


class QdrantStore:

    def __init__(self, collection_name: str = None, vector_dim: int = 1536):
        cfg = _load_qdrant_config()
        host = cfg.get("host", "localhost")
        port = cfg.get("port", 6333)
        self.base_url        = f"http://{host}:{port}"
        self.collection_name = collection_name or cfg.get("collection", "enterprise_knowledge")
        self.vector_dim      = vector_dim
        self._available      = False

        try:
            self._get("/collections")
            self._ensure_collection()
            self._available = True
            print(f"  [qdrant] Connected: {host}:{port} / {self.collection_name}")
        except Exception as e:
            print(f"  [qdrant] Connection failed ({host}:{port}): {e}")
            print(f"  [qdrant] Start Qdrant with: docker run -p 6333:6333 qdrant/qdrant")

    # ═══════════════════════════════════════════════════════════
    # HTTP 基础方法
    # ═══════════════════════════════════════════════════════════

    def _request(self, method: str, path: str, body: Any = None) -> dict:
        """纯 urllib 请求，不用 httpx"""
        url  = self.base_url + path
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def _get(self, path: str) -> dict:
        return self._request("GET", path)

    def _put(self, path: str, body: Any = None) -> dict:
        return self._request("PUT", path, body)

    def _post(self, path: str, body: Any = None) -> dict:
        return self._request("POST", path, body)

    def _delete(self, path: str) -> dict:
        return self._request("DELETE", path)

    # ═══════════════════════════════════════════════════════════
    # Collection 管理
    # ═══════════════════════════════════════════════════════════

    def _ensure_collection(self):
        result = self._get("/collections")
        names  = [c["name"] for c in result.get("result", {}).get("collections", [])]
        if self.collection_name not in names:
            self._put(f"/collections/{self.collection_name}", {
                "vectors": {
                    "size":     self.vector_dim,
                    "distance": "Cosine",
                }
            })
            print(f"  [qdrant] Created collection: {self.collection_name} (dim={self.vector_dim})")

    # ═══════════════════════════════════════════════════════════
    # 公开接口
    # ═══════════════════════════════════════════════════════════

    def add_document(self, doc_id: str, vector: List[float], payload: dict):
        """
        写入文档。
        关键修复：不在 URL 里加 ?wait=true（会导致 400），
        直接用普通 PUT /points 即可。
        """
        if not self._available:
            return
        try:
            self._put(
                f"/collections/{self.collection_name}/points",
                {
                    "points": [{
                        "id":      doc_id,   # 字符串 UUID 和整数都支持
                        "vector":  vector,
                        "payload": payload,
                    }]
                }
            )
        except Exception as e:
            print(f"  [qdrant] add_document error: {e}")

    def search(self, vector: List[float], top_k: int = 3) -> List[Any]:
        """向量搜索，使用 Qdrant 1.9+ 的 /points/query 端点"""
        if not self._available:
            return []
        try:
            result = self._post(
                f"/collections/{self.collection_name}/points/query",
                {
                    "query":        vector,
                    "limit":        top_k,
                    "with_payload": True,
                }
            )
            hits = result.get("result", {}).get("points", [])
            return [_SearchResult(r["score"], r["payload"]) for r in hits]
        except Exception as e:
            print(f"  [qdrant] search error: {e}")
            return []

    def is_available(self) -> bool:
        return self._available


class _SearchResult:
    """与原 qdrant-client ScoredPoint 接口兼容"""
    def __init__(self, score: float, payload: dict):
        self.score   = score
        self.payload = payload

    def __repr__(self):
        src = self.payload.get("source", "")
        txt = self.payload.get("text", "")[:40]
