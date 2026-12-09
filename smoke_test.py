import httpx

BASE = "http://127.0.0.1:8000"
r = httpx.post(f"{BASE}/checkout", json={"user_id": "u1", "items": [{"sku": "sku_mug", "qty": 2, "price_cents": 800}]})
print("checkout:", r.status_code, r.json())
if r.status_code == 200:
    print("get order:", httpx.get(f"{BASE}/orders/{r.json()['order_id']}").json())
for name, port in {"api": 8000, "orders": 8001, "payments": 8002, "worker": 8003}.items():
    try:
        h = httpx.get(f"http://127.0.0.1:{port}/health", timeout=2).json()
        m = httpx.get(f"http://127.0.0.1:{port}/metrics", timeout=2).json()
        print(f"{name:9} health={h['status']:9} rss={m['process']['memory_rss_mb']}MB p95={m['latency_ms']['p95']}ms")
    except httpx.TransportError:
        print(f"{name:9} DOWN (connection refused)")