"""Steady fake traffic so the metrics look alive.
python traffic.py --rps 3 --duration 0     (0 = run until Ctrl+C)
"""
import argparse
import asyncio
import random
import time
from collections import Counter

import httpx

SKUS = [("sku_book", 1200), ("sku_mug", 800), ("sku_shirt", 2500), ("sku_lamp", 4500), ("sku_pen", 150)]


async def one(client: httpx.AsyncClient, base: str, stats: Counter, lat: list, ids: list):
    t0 = time.perf_counter()
    try:
        if ids and random.random() < 0.2:
            r = await client.get(f"{base}/orders/{random.choice(ids)}")
        else:
            items = [{"sku": s, "qty": random.randint(1, 3), "price_cents": p}
                     for s, p in random.sample(SKUS, random.randint(1, 3))]
            r = await client.post(f"{base}/checkout",
                                  json={"user_id": f"user_{random.randint(1, 200)}", "items": items})
            if r.status_code == 200:
                ids.append(r.json()["order_id"])
                del ids[:-200]
        stats[f"{r.status_code // 100}xx"] += 1
    except httpx.TimeoutException:
        stats["timeout"] += 1
    except httpx.TransportError:
        stats["conn_error"] += 1
    lat.append((time.perf_counter() - t0) * 1000)


async def main(rps: float, duration: int, base: str):
    stats, lat, ids = Counter(), [], []
    end = time.time() + duration if duration else float("inf")
    last = time.time()
    async with httpx.AsyncClient(timeout=15) as client:
        tasks = set()
        while time.time() < end:
            await asyncio.sleep(random.expovariate(rps))
            t = asyncio.create_task(one(client, base, stats, lat, ids))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
            if time.time() - last >= 5:
                avg = sum(lat) / len(lat) if lat else 0
                print(f"{dict(stats)}  avg_latency={avg:.0f}ms")
                stats.clear(); lat.clear(); last = time.time()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rps", type=float, default=3)
    ap.add_argument("--duration", type=int, default=0)
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    a = ap.parse_args()
    try:
        asyncio.run(main(a.rps, a.duration, a.base))
    except KeyboardInterrupt:
        pass
