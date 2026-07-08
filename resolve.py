"""
Phase 2: 展開短網址、去重、擷取店名座標。

讀取 data/places.json → 輸出 data/resolved_places.json
"""

import asyncio
import json
import re
from pathlib import Path
from urllib.parse import unquote

import httpx

DATA_DIR = Path(__file__).parent / "data"
CONCURRENCY = 5


def parse_place_from_url(url: str) -> dict:
    info = {"name": None, "lat": None, "lng": None}

    coord_match = re.search(r'@(-?\d+\.\d+),(-?\d+\.\d+)', url)
    if coord_match:
        info["lat"] = float(coord_match.group(1))
        info["lng"] = float(coord_match.group(2))

    place_match = re.search(r'/place/([^/@]+)', url)
    if place_match:
        info["name"] = unquote(place_match.group(1)).replace("+", " ")

    if not info["name"]:
        search_match = re.search(r'/search/([^/@]+)', url)
        if search_match:
            info["name"] = unquote(search_match.group(1)).replace("+", " ")

    if not info["name"]:
        q_match = re.search(r'[?&]q=([^&]+)', url)
        if q_match:
            info["name"] = unquote(q_match.group(1)).replace("+", " ")

    return info


async def resolve_url(client: httpx.AsyncClient, url: str) -> str:
    if "..." in url:
        return url  # truncated, can't resolve
    try:
        resp = await client.get(url, follow_redirects=True)
        return str(resp.url)
    except Exception:
        return url


async def main():
    raw = json.loads((DATA_DIR / "places.json").read_text())
    print(f"原始: {len(raw)} 筆")

    # step 1: deduplicate by original_url, prefer non-truncated
    by_url = {}
    for p in raw:
        url = p["original_url"]
        if url in by_url:
            continue
        # skip truncated if we have the full version
        if "..." in url:
            base = url.replace("...", "")
            full_exists = any(
                r["original_url"].startswith(base) and "..." not in r["original_url"]
                for r in raw
                if r["video_id"] == p["video_id"]
            )
            if full_exists:
                continue
        by_url[url] = p

    unique = list(by_url.values())
    print(f"去重後: {len(unique)} 筆")

    # step 2: resolve short URLs
    resolvable = [p for p in unique if "..." not in p["original_url"]]
    unresolvable = [p for p in unique if "..." in p["original_url"]]
    print(f"可解析: {len(resolvable)}, 截斷無法解析: {len(unresolvable)}")

    sem = asyncio.Semaphore(CONCURRENCY)

    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
    ) as client:
        async def resolve_one(place):
            async with sem:
                url = place["original_url"]
                resolved = await resolve_url(client, url)
                info = parse_place_from_url(resolved)
                place["resolved_url"] = resolved
                place["place_name"] = info["name"]
                place["lat"] = info["lat"]
                place["lng"] = info["lng"]
                return place

        tasks = [resolve_one(p) for p in resolvable]
        done = 0
        results = []
        for coro in asyncio.as_completed(tasks):
            result = await coro
            results.append(result)
            done += 1
            if done % 50 == 0:
                has_name = sum(1 for r in results if r.get("place_name"))
                print(f"  {done}/{len(tasks)} resolved, {has_name} with names")

    # combine
    all_resolved = results + unresolvable

    # final dedup by resolved_url
    seen = set()
    final = []
    for p in all_resolved:
        key = p.get("resolved_url") or p["original_url"]
        # normalize: strip tracking params
        key = re.sub(r'[?&](utm_|entry=|shorturl=).*', '', key)
        if key not in seen:
            seen.add(key)
            final.append(p)

    has_coords = sum(1 for p in final if p.get("lat"))
    has_name = sum(1 for p in final if p.get("place_name"))
    print(f"\n最終: {len(final)} 個地點")
    print(f"  有座標: {has_coords}")
    print(f"  有店名: {has_name}")
    print(f"  無法解析: {len(final) - has_coords}")

    out = DATA_DIR / "resolved_places.json"
    out.write_text(json.dumps(final, ensure_ascii=False, indent=2))
    print(f"\n✓ → {out}")

    # sample
    for p in [x for x in final if x.get("place_name")][:5]:
        print(f"  {p['place_name']} @ ({p['lat']}, {p['lng']})")


if __name__ == "__main__":
    asyncio.run(main())
