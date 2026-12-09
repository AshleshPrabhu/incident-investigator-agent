import httpx

BASE = "http://127.0.0.1:8000"
try:
    r = httpx.post(f"{BASE}/checkout", timeout=10, json={"user_id": "u1", "items": [{"sku": "sku_mug", "qty": 2, "price_cents": 800}]})
    print("checkout:", r.status_code, r.json())
    if r.status_code == 200:
        print("get order:", httpx.get(f"{BASE}/orders/{r.json()['order_id']}", timeout=10).json())
except httpx.TransportError as exc:
    print("checkout: FAILED", type(exc).__name__)
for name, port in {"api": 8000, "orders": 8001, "payments": 8002, "worker": 8003}.items():
    try:
        h = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2).json()
        m = httpx.get(f"http://127.0.0.1:{port}/metrics", timeout=2).json()
        print(f"{name:9} health={h['status']:9} mem={m['process']['memory_mb']}MB p95={m['latency_ms']['p95']}ms")
    except httpx.TransportError:
        print(f"{name:9} DOWN (connection refused)")
