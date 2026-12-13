"""Load test for the control-plane API: many simulated visitors at once.

    uv run python scripts/loadtest_api.py --users 50 --seconds 20
    uv run python scripts/loadtest_api.py --users 100 --streams 30 --base http://localhost:8000

Every simulated user signs in as a guest, then reads the incident list, stats, benchmark and one
incident in a loop. A share of them also holds a live-trace stream open. A separate probe hits
/health once a second to show that the API stays responsive while it is busy.

It reports status codes and latency percentiles. Rate limits (HTTP 429) are the API protecting
itself, so they are counted separately from real failures (5xx or timeouts).
Requires AUTOSRE_GUESTS=1 on the API. All requests come from one IP, so for raw capacity
numbers raise AUTOSRE_RATE_PER_MINUTE first.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time
from collections import Counter

import httpx

READS = ["/incidents", "/stats", "/benchmark"]


def pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p / 100 * len(xs)))]


async def user(base: str, end: float, codes: Counter[int], lat: list[float], incident: str) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=15) as c:
        try:
            r = await c.post("/auth/guest")
            if r.status_code != 200:
                codes[r.status_code] += 1
                return
            h = {"Authorization": f"Bearer {r.json()['token']}"}
        except httpx.HTTPError:
            codes[0] += 1
            return
        i = 0
        while time.time() < end:
            path = f"/incidents/{incident}" if i % 4 == 3 else READS[i % 3]
            i += 1
            t0 = time.perf_counter()
            try:
                resp = await c.get(path, headers=h)
                codes[resp.status_code] += 1
                if resp.status_code == 200:
                    lat.append((time.perf_counter() - t0) * 1000)
            except httpx.HTTPError:
                codes[0] += 1  # timeout or connection error: a real failure
            await asyncio.sleep(0.2)


async def streamer(base: str, end: float, opened: Counter[str], token: str, incident: str) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=None) as c:
        try:
            async with c.stream(
                "GET", f"/incidents/{incident}/events", params={"token": token}
            ) as r:
                opened[str(r.status_code)] += 1
                async for _ in r.aiter_lines():
                    if time.time() > end:
                        break
        except httpx.HTTPError:
            opened["error"] += 1


async def probe(base: str, end: float, lat: list[float], fails: list[int]) -> None:
    async with httpx.AsyncClient(base_url=base, timeout=5) as c:
        while time.time() < end:
            t0 = time.perf_counter()
            try:
                r = await c.get("/health")
                (lat if r.status_code == 200 else fails).append(
                    (time.perf_counter() - t0) * 1000 if r.status_code == 200 else 1
                )
            except httpx.HTTPError:
                fails.append(1)
            await asyncio.sleep(1)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8000")
    ap.add_argument("--users", type=int, default=50)
    ap.add_argument("--streams", type=int, default=0, help="extra live-trace viewers")
    ap.add_argument("--seconds", type=int, default=20)
    a = ap.parse_args()

    async with httpx.AsyncClient(base_url=a.base, timeout=10) as c:
        g = await c.post("/auth/guest")
        if g.status_code != 200:
            print(f"guest sign-in failed ({g.status_code}): start the API with AUTOSRE_GUESTS=1")
            return 2
        token = g.json()["token"]
        rows = (await c.get("/incidents", headers={"Authorization": f"Bearer {token}"})).json()
    if not rows:
        print("no incidents to read: run `make seed-demo` first")
        return 2
    incident = rows[0]["id"]

    end = time.time() + a.seconds
    codes: Counter[int] = Counter()
    lat: list[float] = []
    opened: Counter[str] = Counter()
    hlat: list[float] = []
    hfail: list[int] = []
    tasks = [user(a.base, end, codes, lat, incident) for _ in range(a.users)]
    tasks += [streamer(a.base, end, opened, token, incident) for _ in range(a.streams)]
    tasks.append(probe(a.base, end, hlat, hfail))
    t0 = time.time()
    await asyncio.gather(*tasks)
    took = time.time() - t0

    total = sum(codes.values())
    bad = sum(n for k, n in codes.items() if k == 0 or k >= 500)
    print(f"\n{a.users} users + {a.streams} streams for {took:.0f}s against {a.base}")
    print(f"requests: {total} ({total / took:.0f}/s)   by status: {dict(sorted(codes.items()))}")
    if lat:
        p50, p95, p99 = pct(lat, 50), pct(lat, 95), pct(lat, 99)
        print(f"latency of successful reads: p50 {p50:.0f} ms, p95 {p95:.0f} ms, p99 {p99:.0f} ms")
    if opened:
        print(f"live streams: {dict(opened)} (429 = the cap protecting the server)")
    med = statistics.median(hlat) if hlat else 0
    worst = max(hlat) if hlat else 0
    print(
        f"health probe: {len(hlat)} ok, {len(hfail)} failed, "
        f"median {med:.0f} ms, max {worst:.0f} ms"
    )
    print(f"real failures (5xx, timeouts, connection errors): {bad}")
    return 1 if bad or hfail else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
