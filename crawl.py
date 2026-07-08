"""
YouTube 頻道地圖連結爬蟲 — 從影片描述 + 頻道主留言擷取 Google Maps 地點。

用法: python crawl.py
輸出: data/videos.json, data/places.json
"""

import asyncio
import json
import re
from pathlib import Path

import httpx

CHANNEL_ID = "UCgce2IIxnms4S2g_2vVZdnQ"
COOKIE_FILE = Path.home() / ".claude/cookies/youtube.json"
OUTPUT_DIR = Path(__file__).parent / "data"

INNERTUBE_API = "https://www.youtube.com/youtubei/v1"
INNERTUBE_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"

CONTEXT = {
    "client": {
        "clientName": "WEB",
        "clientVersion": "2.20260701.00.00",
        "hl": "zh-TW",
    }
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Content-Type": "application/json",
    "Origin": "https://www.youtube.com",
    "Referer": "https://www.youtube.com/",
}

MAPS_RE = re.compile(
    r'https?://(?:'
    r'(?:www\.)?google\.[a-z.]+/maps/(?:place|search|dir)/[^\s<>")\]]*'
    r'|maps\.app\.goo\.gl/[^\s<>")\]]*'
    r'|goo\.gl/maps/[^\s<>")\]]*'
    r'|maps\.google\.[a-z.]+/[^\s<>")\]]*'
    r'|(?:www\.)?google\.[a-z.]+/maps\?[^\s<>")\]]*'
    r')'
)

REQUEST_DELAY = 1.5  # seconds


def load_cookie_string() -> str:
    data = json.loads(COOKIE_FILE.read_text())
    return data.get("cookie_string", "")


def extract_maps_links(text: str) -> list[str]:
    return list(set(MAPS_RE.findall(text)))


def _collect(obj, key, results):
    """Recursively collect dicts that contain `key`."""
    if isinstance(obj, dict):
        if key in obj:
            results.append(obj[key])
        for v in obj.values():
            _collect(v, key, results)
    elif isinstance(obj, list):
        for item in obj:
            _collect(item, key, results)


def _find_all(obj, key):
    results = []
    _collect(obj, key, results)
    return results


class YouTubeCrawler:
    def __init__(self):
        self.client = httpx.AsyncClient(
            headers={**HEADERS, "Cookie": load_cookie_string()},
            timeout=30.0,
        )

    async def _post(self, endpoint: str, body: dict) -> dict:
        url = f"{INNERTUBE_API}/{endpoint}?key={INNERTUBE_KEY}&prettyPrint=false"
        resp = await self.client.post(url, json=body)
        resp.raise_for_status()
        return resp.json()

    # ── Phase 1: get all video IDs ──

    async def get_all_videos(self) -> list[dict]:
        body = {
            "context": CONTEXT,
            "browseId": CHANNEL_ID,
            "params": "EgZ2aWRlb3PyBgQKAjoA",
        }
        data = await self._post("browse", body)
        videos = self._parse_video_renderers(data)
        cont = self._find_continuation_token(data)

        page = 1
        while cont:
            print(f"  📄 page {page}, {len(videos)} videos")
            await asyncio.sleep(REQUEST_DELAY)
            data = await self._post("browse", {"context": CONTEXT, "continuation": cont})
            batch = self._parse_video_renderers(data)
            if not batch:
                break
            videos.extend(batch)
            cont = self._find_continuation_token(data)
            page += 1

        print(f"  ✓ {len(videos)} videos total")
        return videos

    def _parse_video_renderers(self, data: dict) -> list[dict]:
        results = []
        for r in _find_all(data, "richItemRenderer"):
            # new format: lockupViewModel
            vm = r.get("content", {}).get("lockupViewModel", {})
            if vm.get("contentId"):
                title = (
                    vm.get("metadata", {})
                    .get("lockupMetadataViewModel", {})
                    .get("title", {})
                    .get("content", "")
                )
                results.append({"videoId": vm["contentId"], "title": title})
                continue
            # legacy format: videoRenderer
            vr = r.get("content", {}).get("videoRenderer", {})
            if vr.get("videoId"):
                runs = vr.get("title", {}).get("runs", [])
                title = "".join(run.get("text", "") for run in runs)
                results.append({"videoId": vr["videoId"], "title": title})
        return results

    def _find_continuation_token(self, obj) -> str | None:
        tokens = _find_all(obj, "continuationItemRenderer")
        for t in tokens:
            ep = t.get("continuationEndpoint", {})
            cmd = ep.get("continuationCommand", {})
            token = cmd.get("token")
            if token:
                return token
        return None

    # ── Phase 2: video description + owner comments ──

    async def get_video_details(self, video_id: str) -> dict:
        body = {"context": CONTEXT, "videoId": video_id}
        data = await self._post("next", body)

        desc, desc_urls = self._extract_description_and_urls(data)
        comments_cont = self._extract_comments_continuation(data)

        owner_comments = []
        if comments_cont:
            owner_comments = await self._fetch_owner_comments(comments_cont)

        return {
            "description": desc,
            "description_urls": desc_urls,
            "owner_comments": owner_comments,
        }

    def _extract_description_and_urls(self, data: dict) -> tuple[str, list[str]]:
        """Extract description text AND full URLs from commandRuns."""
        desc_text = ""
        urls = []

        for panel in data.get("engagementPanels", []):
            renderer = (
                panel.get("engagementPanelSectionListRenderer", {})
                .get("content", {})
                .get("structuredDescriptionContentRenderer", {})
            )
            for item in renderer.get("items", []):
                body = item.get("expandableVideoDescriptionBodyRenderer", {})
                attr = body.get("attributedDescriptionBodyText", {})

                if attr.get("content"):
                    desc_text = desc_text or attr["content"]

                # commandRuns contain the FULL URLs (not truncated)
                for cr in attr.get("commandRuns", []):
                    raw_url = (
                        cr.get("onTap", {})
                        .get("innertubeCommand", {})
                        .get("urlEndpoint", {})
                        .get("url", "")
                    )
                    if not raw_url:
                        continue
                    # unwrap YouTube redirect
                    if "redir_token" in raw_url or "youtube.com/redirect" in raw_url:
                        from urllib.parse import parse_qs, urlparse
                        actual = parse_qs(urlparse(raw_url).query).get("q", [raw_url])[0]
                    else:
                        actual = raw_url
                    urls.append(actual)

        if not desc_text:
            descs = _find_all(data, "description")
            for d in descs:
                if isinstance(d, dict):
                    runs = d.get("runs", [])
                    if runs:
                        desc_text = "".join(r.get("text", "") for r in runs)
                        break
                    if d.get("simpleText"):
                        desc_text = d["simpleText"]
                        break

        return desc_text, urls

    def _extract_comments_continuation(self, data: dict) -> str | None:
        # comments live in itemSectionRenderer inside twoColumnWatchNextResults
        results_contents = (
            data.get("contents", {})
            .get("twoColumnWatchNextResults", {})
            .get("results", {})
            .get("results", {})
            .get("contents", [])
        )
        for item in results_contents:
            section = item.get("itemSectionRenderer", {})
            for c in section.get("contents", []):
                cont_renderer = c.get("continuationItemRenderer", {})
                token = (
                    cont_renderer.get("continuationEndpoint", {})
                    .get("continuationCommand", {})
                    .get("token")
                )
                if token and "comment" in (
                    section.get("sectionIdentifier", "")
                    + cont_renderer.get("continuationEndpoint", {})
                    .get("commandMetadata", {})
                    .get("webCommandMetadata", {})
                    .get("apiUrl", "")
                ):
                    return token
        # fallback: any continuation that points to comment_service_ajax
        for t in _find_all(data, "continuationItemRenderer"):
            api = (
                t.get("continuationEndpoint", {})
                .get("commandMetadata", {})
                .get("webCommandMetadata", {})
                .get("apiUrl", "")
            )
            if "comment" in api:
                return t["continuationEndpoint"]["continuationCommand"]["token"]
        return None

    async def _fetch_owner_comments(self, continuation: str) -> list[str]:
        owner_texts = []
        max_pages = 10

        for _ in range(max_pages):
            await asyncio.sleep(REQUEST_DELAY)
            try:
                data = await self._post("next", {"context": CONTEXT, "continuation": continuation})
            except httpx.HTTPStatusError:
                break

            # new format: entityBatchUpdate mutations
            mutations = (
                data.get("frameworkUpdates", {})
                .get("entityBatchUpdate", {})
                .get("mutations", [])
            )
            for m in mutations:
                cep = m.get("payload", {}).get("commentEntityPayload")
                if not cep:
                    continue
                author_id = cep.get("author", {}).get("channelId", "")
                if author_id == CHANNEL_ID:
                    text = cep.get("properties", {}).get("content", {}).get("content", "")
                    if text:
                        owner_texts.append(text)

            # legacy format fallback
            if not mutations:
                for cr in _find_all(data, "commentRenderer"):
                    author_id = (
                        cr.get("authorEndpoint", {})
                        .get("browseEndpoint", {})
                        .get("browseId", "")
                    )
                    if author_id == CHANNEL_ID:
                        runs = cr.get("contentText", {}).get("runs", [])
                        text = "".join(r.get("text", "") for r in runs)
                        if text:
                            owner_texts.append(text)

            # next page of comments
            endpoints = data.get("onResponseReceivedEndpoints", [])
            next_cont = None
            for ep in endpoints:
                cmd = ep.get("reloadContinuationItemsCommand") or ep.get("appendContinuationItemsAction", {})
                for item in cmd.get("continuationItems", []):
                    cir = item.get("continuationItemRenderer", {})
                    token = (
                        cir.get("continuationEndpoint", {})
                        .get("continuationCommand", {})
                        .get("token")
                    )
                    if token:
                        next_cont = token
            if not next_cont:
                break
            continuation = next_cont

        return owner_texts

    # ── Phase 3: resolve short URLs ──

    async def resolve_url(self, url: str) -> str:
        if "goo.gl" not in url and "maps.app" not in url:
            return url
        try:
            resp = await self.client.head(url, follow_redirects=True, timeout=10.0)
            return str(resp.url)
        except Exception:
            return url

    async def close(self):
        await self.client.aclose()


def parse_place_from_url(url: str) -> dict:
    """Extract place name and coordinates from a Google Maps URL."""
    info = {"url": url, "name": None, "lat": None, "lng": None}

    # coordinates: @LAT,LNG
    coord_match = re.search(r'@(-?\d+\.\d+),(-?\d+\.\d+)', url)
    if coord_match:
        info["lat"] = float(coord_match.group(1))
        info["lng"] = float(coord_match.group(2))

    # place name from /place/NAME/
    place_match = re.search(r'/place/([^/@]+)', url)
    if place_match:
        from urllib.parse import unquote
        info["name"] = unquote(place_match.group(1)).replace("+", " ")

    # search query from /search/NAME or ?q=NAME
    if not info["name"]:
        search_match = re.search(r'/search/([^/@]+)', url)
        if search_match:
            from urllib.parse import unquote
            info["name"] = unquote(search_match.group(1)).replace("+", " ")

    if not info["name"]:
        q_match = re.search(r'[?&]q=([^&]+)', url)
        if q_match:
            from urllib.parse import unquote
            info["name"] = unquote(q_match.group(1)).replace("+", " ")

    return info


async def main():
    OUTPUT_DIR.mkdir(exist_ok=True)
    crawler = YouTubeCrawler()

    try:
        # ── Phase 1 ──
        print("=== Phase 1: 取得全部影片 ===")
        cache = OUTPUT_DIR / "videos.json"
        if cache.exists():
            videos = json.loads(cache.read_text())
            print(f"  ✓ 使用快取 ({len(videos)} videos)")
        else:
            videos = await crawler.get_all_videos()
            cache.write_text(json.dumps(videos, ensure_ascii=False, indent=2))

        # ── Phase 2 ──
        print(f"\n=== Phase 2: 掃描 {len(videos)} 部影片的描述 + 頻道主留言 ===")
        all_places = []
        progress_file = OUTPUT_DIR / "progress.json"
        done_ids = set()
        if progress_file.exists():
            existing = json.loads(progress_file.read_text())
            all_places = existing
            done_ids = {p["video_id"] for p in existing}
            print(f"  ✓ 已有 {len(done_ids)} 部影片的進度")

        for i, video in enumerate(videos):
            vid = video["videoId"]
            title = video["title"]

            if vid in done_ids:
                continue

            print(f"  [{i+1}/{len(videos)}] {title[:60]}")
            await asyncio.sleep(REQUEST_DELAY)

            try:
                details = await crawler.get_video_details(vid)
            except Exception as e:
                print(f"    ✗ {e}")
                continue

            if details["owner_comments"]:
                print(f"    💬 {len(details['owner_comments'])} 則頻道主留言")

            # collect maps links from: 1) commandRuns URLs, 2) description text, 3) owner comments
            maps_links = set()

            # full URLs from commandRuns (most reliable)
            for url in details["description_urls"]:
                if MAPS_RE.search(url):
                    maps_links.add(url)

            # fallback: regex on description text (may be truncated)
            for url in extract_maps_links(details["description"]):
                maps_links.add(url)

            # owner comments
            for comment in details["owner_comments"]:
                for url in extract_maps_links(comment):
                    maps_links.add(url)

            if maps_links:
                print(f"    🗺️  {len(maps_links)} 個地圖連結")
                for link in maps_links:
                    resolved = await crawler.resolve_url(link)
                    place_info = parse_place_from_url(resolved)
                    all_places.append({
                        "video_id": vid,
                        "video_title": title,
                        "original_url": link,
                        "resolved_url": resolved,
                        "place_name": place_info["name"],
                        "lat": place_info["lat"],
                        "lng": place_info["lng"],
                    })

            done_ids.add(vid)
            # checkpoint every 20 videos
            if len(done_ids) % 20 == 0:
                progress_file.write_text(json.dumps(all_places, ensure_ascii=False, indent=2))

        # save final
        output = OUTPUT_DIR / "places.json"
        output.write_text(json.dumps(all_places, ensure_ascii=False, indent=2))
        print(f"\n✓ 完成！共 {len(all_places)} 個地點 → {output}")

    finally:
        await crawler.close()


if __name__ == "__main__":
    asyncio.run(main())
