"""
最终诊断：直接用 httpx 测试（qdrant-client 内部使用 httpx）
"""
import urllib.request, json

print("=== 方案1：直接绕过 qdrant-client，用 urllib 操作 Qdrant REST API ===")
print("这是最可靠的方案，完全不依赖 httpx\n")

BASE = "http://localhost:6333"

def qdrant_request(method, path, body=None):
    url = BASE + path
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

# 测试基本操作
try:
    r = qdrant_request("GET", "/collections")
    print(f"✓ GET /collections: {r}")
except Exception as e:
    print(f"✗ {e}")

# 测试 httpx（qdrant-client 内部用的库）
print("\n=== 方案2：httpx 直连测试 ===")
try:
    import httpx
    with httpx.Client() as client:
        r = client.get(f"{BASE}/collections")
        print(f"✓ httpx GET /collections: {r.status_code} {r.text[:80]}")
        r2 = client.get(f"{BASE}/")
        print(f"✓ httpx GET /: {r2.status_code} {r2.text[:80]}")
except Exception as e:
    print(f"✗ httpx 失败: {e}")

# 测试 httpx http2
print("\n=== 方案3：httpx http2=True 测试 ===")
try:
    import httpx
    with httpx.Client(http2=True) as client:
        r = client.get(f"{BASE}/collections")
        print(f"✓ httpx http2 /collections: {r.status_code}")
except Exception as e:
    print(f"✗ httpx http2 失败: {e}")

print("\n=== 方案4：强制使用 urllib 的纯 REST 客户端（绕过 httpx）===")
print("如果 httpx 有问题，可以用这个方案替代 qdrant-client")