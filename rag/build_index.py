"""
build_index.py  v4.0
=====================
完全用 urllib 操作 Qdrant，加入详细的写入验证。
"""

import sys
import uuid
import json
import urllib.request
import urllib.error
from pathlib import Path

RAG_DIR  = Path(__file__).resolve().parent
ROOT_DIR = RAG_DIR.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

try:
    from .chunker            import TextChunker
    from .embedding_provider import EmbeddingProvider
except ImportError:
    from chunker             import TextChunker
    from embedding_provider  import EmbeddingProvider


def _load_config() -> dict:
    cfg_path = ROOT_DIR / "config.json"
    if cfg_path.exists():
        with open(cfg_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def _req(base_url, method, path, body=None, verbose=False):
    """发送请求并返回 (ok, response_dict_or_error_str)"""
    url  = base_url + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"} if data else {}
    req  = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            resp = json.loads(r.read().decode("utf-8"))
            if verbose:
                print(f"    [{method} {path}] → {r.status}: {str(resp)[:80]}")
            return True, resp
    except urllib.error.HTTPError as e:
        err = e.read().decode()[:300]
        if verbose:
            print(f"    [{method} {path}] → {e.code}: {err}")
        return False, f"HTTP {e.code}: {err}"
    except Exception as e:
        if verbose:
            print(f"    [{method} {path}] → ERROR: {e}")
        return False, str(e)


def build_index(policy_dir: Path = None):
    cfg        = _load_config()
    qdrant_cfg = cfg.get("qdrant", {})
    host       = qdrant_cfg.get("host", "localhost")
    port       = qdrant_cfg.get("port", 6333)
    collection = qdrant_cfg.get("collection", "enterprise_knowledge")
    base_url   = f"http://{host}:{port}"

    if policy_dir is None:
        policy_dir = ROOT_DIR / "data" / "policies"
    policy_dir = Path(policy_dir)

    # 创建样本文档（如果目录不存在）
    if not policy_dir.exists():
        print(f"[build_index] Policy directory not found: {policy_dir}")
        print(f"[build_index] Creating directory and adding sample policy...")
        policy_dir.mkdir(parents=True, exist_ok=True)
        sample = policy_dir / "sample_policy.txt"
        sample.write_text(
            "Enterprise Leave Policy\n\n"
            "Employees are entitled to 15 days of annual leave per year.\n\n"
            "Leave must be applied at least 3 working days in advance.\n\n"
            "Manager approval is required for leave exceeding 5 consecutive days.\n",
            encoding="utf-8",
        )
        print(f"[build_index] Sample policy created: {sample}")

    # 初始化 embedding
    embedder = EmbeddingProvider()
    dim      = embedder.get_vector_dim()

    # 验证 Qdrant 连接
    ok, resp = _req(base_url, "GET", "/collections", verbose=False)
    if not ok:
        print(f"[build_index] Qdrant not available: {resp}")
        print(f"[build_index] Start Qdrant with: docker run -p 6333:6333 qdrant/qdrant")
        return

    # 确保 collection 存在
    names = [c["name"] for c in resp.get("result", {}).get("collections", [])]
    if collection not in names:
        ok, r = _req(base_url, "PUT", f"/collections/{collection}", {
            "vectors": {"size": dim, "distance": "Cosine"}
        })
        print(f"  [qdrant] {'Created' if ok else 'Failed to create'} collection: {collection} (dim={dim})")
        if not ok:
            print(f"  Error: {r}")
            return

    print(f"  [qdrant] Connected: {host}:{port} / {collection}")

    # 测试写入一条 → 立即验证
    print(f"\n[build_index] Testing write with verbose mode...")
    test_vec = [0.0] * dim
    test_id  = str(uuid.uuid4())
    ok, resp = _req(base_url, "PUT",
        f"/collections/{collection}/points",
        {"points": [{"id": test_id, "vector": test_vec, "payload": {"text": "TEST"}}]},
        verbose=True
    )
    if not ok:
        print(f"[build_index] Write test FAILED: {resp}")
        print(f"[build_index] Cannot index documents.")
        return
    else:
        # 验证写入后能查到
        ok2, resp2 = _req(base_url, "GET", f"/collections/{collection}", verbose=True)
        if ok2:
            count = resp2.get("result", {}).get("points_count", 0)
            print(f"[build_index] Write test OK — points_count after test: {count}")
        # 删除测试文档
        _req(base_url, "POST",
            f"/collections/{collection}/points/delete",
            {"points": [test_id]},
            verbose=False
        )

    # 正式索引
    chunker   = TextChunker(chunk_size=500, chunk_overlap=50)
    txt_files = list(policy_dir.glob("*.txt"))

    if not txt_files:
        print(f"[build_index] No .txt files found in {policy_dir}")
        return

    print(f"\n[build_index] Found {len(txt_files)} file(s) in {policy_dir}")
    total_ok  = 0
    total_err = 0

    for file in txt_files:
        print(f"[build_index] Processing: {file.name}")
        try:
            chunks = chunker.chunk_file(file)
            print(f"  → {len(chunks)} chunks")
            file_ok = 0

            for i, chunk in enumerate(chunks):
                vector = embedder.embed(chunk)
                doc_id = str(uuid.uuid4())

                ok, resp = _req(
                    base_url, "PUT",
                    f"/collections/{collection}/points",
                    {
                        "points": [{
                            "id":      doc_id,
                            "vector":  vector,
                            "payload": {
                                "text":   chunk,
                                "source": file.name,
                            }
                        }]
                    },
                    verbose=(i == 0)  # 每个文件第一个 chunk 打印详情
                )
                if ok:
                    file_ok   += 1
                    total_ok  += 1
                else:
                    total_err += 1
                    print(f"  [WRITE ERROR chunk {i+1}]: {resp}")

            print(f"  → {file_ok}/{len(chunks)} chunks written OK")

        except Exception as e:
            print(f"  [ERROR] {file.name}: {e}")

    # 等待 Qdrant 异步写入完成（acknowledged → completed）
    import time
    print(f"\n[build_index] Waiting for Qdrant to finish indexing...")
    for i in range(10):
        time.sleep(1)
        ok, resp = _req(base_url, "GET", f"/collections/{collection}")
        if ok:
            count = resp.get("result", {}).get("points_count", 0)
            indexed = resp.get("result", {}).get("indexed_vectors_count", 0)
            print(f"  [{i+1}s] points={count}, indexed_vectors={indexed}")
            if count >= total_ok:
                print(f"  ✓ All {count} points confirmed in Qdrant")
                break
    else:
        print(f"  ⚠ Timeout — final count may be incomplete")

    print(f"\n[build_index] Done.")
    print(f"  Written:  {total_ok} chunks")
    print(f"  Errors:   {total_err} chunks")
    print(f"  Verified: {count} points in Qdrant")


if __name__ == "__main__":
    build_index()