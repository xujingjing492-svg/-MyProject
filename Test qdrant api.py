"""测试 wait=true 的正确用法"""
import urllib.request, urllib.error, json, uuid

BASE       = "http://localhost:6333"
COLLECTION = "enterprise_knowledge"
fake_vec   = [0.1] * 1536

def req(method, path, body=None):
    url  = BASE + path
    data = json.dumps(body, ensure_ascii=False).encode() if body else None
    hdrs = {"Content-Type": "application/json"} if data else {}
    r    = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]

# 测试不同的 wait 写法
tests = [
    ("PUT /points?wait=true",
     "PUT", f"/collections/{COLLECTION}/points?wait=true",
     {"points": [{"id": str(uuid.uuid4()), "vector": fake_vec, "payload": {"text": "t1"}}]}),

    ("PUT /points 不带wait (async)",
     "PUT", f"/collections/{COLLECTION}/points",
     {"points": [{"id": str(uuid.uuid4()), "vector": fake_vec, "payload": {"text": "t2"}}]}),

    ("PUT /points 带 ordering 字段",
     "PUT", f"/collections/{COLLECTION}/points",
     {"points": [{"id": str(uuid.uuid4()), "vector": fake_vec, "payload": {"text": "t3"}}],
      "ordering": "strong"}),
]

for name, method, path, body in tests:
    s, d = req(method, path, body)
    status_val = d.get("result", {}).get("status", "?") if isinstance(d, dict) else "error"
    print(f"{'✓' if s==200 else '✗'} {name}")
    print(f"  HTTP {s} | result.status = {status_val}")
    if s != 200:
        print(f"  Error: {str(d)[:150]}")

# 等一秒后查看数量
import time
time.sleep(2)
s, d = req("GET", f"/collections/{COLLECTION}")
count = d['result']['points_count'] if isinstance(d, dict) else "?"
print(f"\n2秒后 points_count = {count}")