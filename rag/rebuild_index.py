"""
rebuild_index.py — 删除旧 collection 并重新构建索引
当向量维度改变时使用此脚本

运行：python -m rag.rebuild_index
"""
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def delete_collection(base_url: str, collection: str):
    """删除已有 collection"""
    try:
        req = urllib.request.Request(
            f"{base_url}/collections/{collection}",
            method="DELETE"
        )
        urllib.request.urlopen(req, timeout=10)
        print(f"[rebuild] Deleted collection: {collection}")
    except Exception as e:
        print(f"[rebuild] Delete skipped ({e})")

if __name__ == "__main__":
    import json

    # 读取配置
    cfg_path = ROOT / "config.json"
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)

    qdrant_cfg = cfg.get("qdrant", {})
    host       = qdrant_cfg.get("host", "localhost")
    port       = qdrant_cfg.get("port", 6333)
    collection = qdrant_cfg.get("collection", "enterprise_knowledge")
    base_url   = f"http://{host}:{port}"

    print(f"[rebuild] Rebuilding index for collection: {collection}")
    delete_collection(base_url, collection)

    # 重新构建
    try:
        from rag.build_index import build_index
        build_index()
    except ImportError:
        from build_index import build_index
        build_index()