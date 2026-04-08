#!/usr/bin/env python3
"""
Discover YouTube channels in a region via Data API v3, then keep only those
with subscriber counts strictly between min_subs and max_subs (default >50k and <200k).
Requires YouTube Data API v3 enabled on the GCP project and a key allowed to call it.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from typing import Any

import requests
from dotenv import load_dotenv

SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"


class YouTubeApiError(Exception):
    """Non-success response from the Data API (message is safe to log; no URL)."""


# Broad single-token searches to diversify channel discovery (region still applies).
DEFAULT_QUERIES: list[str] = [
    "gaming", "minecraft", "roblox", "fortnite", "valorant", "call of duty",
    "mobile", "iphone", "android", "tech", "coding", "python", "javascript",
    "crypto", "finance", "investing", "business", "startup", "marketing",
    "fitness", "workout", "yoga", "crossfit", "running", "cycling",
    "cooking", "recipes", "baking", "vegan", "bbq", "food",
    "travel", "vlog", "van life", "camping", "hiking",
    "beauty", "makeup", "skincare", "fashion", "streetwear",
    "music", "hip hop", "rock", "guitar", "piano", "dj",
    "comedy", "skit", "podcast", "commentary",
    "news", "politics", "sports", "nba", "nfl", "soccer", "ufc", "boxing",
    "cars", "motorcycle", "diy", "woodworking", "3d printing",
    "art", "drawing", "animation", "photography",
    "science", "space", "history", "documentary", "education", "math",
    "kids", "family", "pets", "dogs", "cats", "gardening", "plants",
    "books", "movies", "reviews", "horror", "anime", "manga",
    "pokemon", "lego", "asmr", "meditation", "motivation",
    "real estate", "luxury", "unboxing", "reaction", "shorts",
    "streaming", "esports", "speedrun", "modding", "linux", "ai",
    "health", "nutrition", "parenting", "crafts", "sewing", "knitting",
]


def parse_subscriber_count(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def search_channel_ids(
    api_key: str,
    region: str,
    query: str,
    max_pages: int,
    order: str,
) -> tuple[list[str], int]:
    """Paginate search.list (type=channel); return (channel IDs in order, pages used)."""
    seen: set[str] = set()
    ordered: list[str] = []
    page_token: str | None = None
    pages = 0

    while pages < max_pages:
        params: dict[str, Any] = {
            "part": "snippet",
            "type": "channel",
            "regionCode": region,
            "maxResults": 50,
            "key": api_key,
            "order": order,
        }
        # search.list requires a query term for most use cases.
        q = query.strip() or "a"
        params["q"] = q
        if page_token:
            params["pageToken"] = page_token

        r = requests.get(SEARCH_URL, params=params, timeout=30)
        if r.status_code != 200:
            print(f"search.list error {r.status_code}: {r.text}", file=sys.stderr)
            raise YouTubeApiError(f"search.list HTTP {r.status_code}")

        data = r.json()
        for item in data.get("items", []):
            cid = item.get("id", {}).get("channelId") or item.get("snippet", {}).get(
                "channelId"
            )
            if cid and cid not in seen:
                seen.add(cid)
                ordered.append(cid)

        page_token = data.get("nextPageToken")
        pages += 1
        if not page_token:
            break
        time.sleep(0.05)

    return ordered, pages


def fetch_channel_stats(
    api_key: str, channel_ids: list[str]
) -> list[dict[str, Any]]:
    """channels.list with statistics + snippet for up to 50 IDs per request."""
    out: list[dict[str, Any]] = []
    for i in range(0, len(channel_ids), 50):
        batch = channel_ids[i : i + 50]
        params = {
            "part": "statistics,snippet",
            "id": ",".join(batch),
            "key": api_key,
        }
        r = requests.get(CHANNELS_URL, params=params, timeout=30)
        if r.status_code != 200:
            print(f"channels.list error {r.status_code}: {r.text}", file=sys.stderr)
            raise YouTubeApiError(f"channels.list HTTP {r.status_code}")
        data = r.json()
        out.extend(data.get("items", []))
        time.sleep(0.05)
    return out


def fetch_channel_stats_partial(
    api_key: str, channel_ids: list[str]
) -> list[dict[str, Any]]:
    """channels.list in batches; stop on first error and return items fetched so far."""
    out: list[dict[str, Any]] = []
    for i in range(0, len(channel_ids), 50):
        batch = channel_ids[i : i + 50]
        params = {
            "part": "statistics,snippet",
            "id": ",".join(batch),
            "key": api_key,
        }
        r = requests.get(CHANNELS_URL, params=params, timeout=30)
        if r.status_code != 200:
            print(f"channels.list error {r.status_code}: {r.text}", file=sys.stderr)
            print(
                "Stopping channel fetch; using batches completed so far.",
                file=sys.stderr,
            )
            break
        data = r.json()
        out.extend(data.get("items", []))
        time.sleep(0.05)
    return out


def write_id_checkpoint(path: str, channel_ids: list[str]) -> None:
    """One channel ID per line so a crashed run can be resumed or post-processed."""
    if not path:
        return
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for cid in channel_ids:
            f.write(cid + "\n")


def read_id_checkpoint(path: str) -> list[str]:
    if not path or not os.path.isfile(path):
        return []
    out: list[str] = []
    seen: set[str] = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            cid = line.strip()
            if cid and cid not in seen:
                seen.add(cid)
                out.append(cid)
    return out


def main() -> None:
    load_dotenv()
    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        print("Set YOUTUBE_API_KEY in .env or the environment.", file=sys.stderr)
        sys.exit(1)

    parser = argparse.ArgumentParser(
        description="Find channels in a region with subscribers between min and max (exclusive)."
    )
    parser.add_argument(
        "--region",
        default="US",
        help="ISO 3166-1 alpha-2 regionCode for search.list (default US).",
    )
    parser.add_argument(
        "--query",
        action="append",
        dest="queries",
        default=None,
        metavar="TERM",
        help="search.list q term (repeatable). If omitted, a built-in list of broad "
        "terms is used.",
    )
    parser.add_argument(
        "--queries-file",
        default="",
        help="Path to a text file with one search query per line (# comments ok).",
    )
    parser.add_argument(
        "--min-subs",
        type=int,
        default=50_000,
        help="Lower bound exclusive: subscribers must be greater than this (default 50000).",
    )
    parser.add_argument(
        "--max-subs",
        type=int,
        default=200_000,
        help="Upper bound exclusive: subscribers must be less than this (default 200000).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=2,
        help="Max search.list pages per query term (50 results per page).",
    )
    parser.add_argument(
        "--max-total-search-pages",
        type=int,
        default=100,
        help="Stop after this many search.list pages across all queries (100 ≈ 10k "
        "quota units; adjust to your daily limit).",
    )
    parser.add_argument(
        "--order",
        default="relevance",
        choices=("relevance", "date", "rating", "title", "videoCount", "viewCount"),
        help="search.list order parameter (default relevance).",
    )
    parser.add_argument(
        "--output",
        default="output/channels.csv",
        help="CSV path (default output/channels.csv). Use '-' for JSON lines on stdout.",
    )
    parser.add_argument(
        "--id-checkpoint",
        default="output/discovered_channel_ids.txt",
        help="After each search term, rewrite this file with all channel IDs collected so "
        "far (crash-safe). Empty string disables.",
    )
    parser.add_argument(
        "--resume-ids-from",
        default="",
        help="Start from this ID list file (one UC… per line); skip search, only run "
        "channels.list and CSV filter.",
    )
    args = parser.parse_args()

    if args.max_subs <= args.min_subs:
        print("--max-subs must be greater than --min-subs.", file=sys.stderr)
        sys.exit(1)

    queries: list[str] = []
    if args.queries:
        queries.extend(q.strip() for q in args.queries if q.strip())
    if args.queries_file:
        path = args.queries_file
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                queries.append(line)
    if not queries:
        queries = list(DEFAULT_QUERIES)

    dedup: set[str] = set()
    channel_ids: list[str] = []
    search_pages_used = 0
    search_stopped_early = False

    if args.resume_ids_from:
        channel_ids = read_id_checkpoint(args.resume_ids_from)
        dedup = set(channel_ids)
        print(
            f"Resuming from {args.resume_ids_from}: {len(channel_ids)} IDs",
            file=sys.stderr,
        )
    else:
        for q in queries:
            if search_pages_used >= args.max_total_search_pages:
                break
            budget = args.max_total_search_pages - search_pages_used
            pages_for_term = min(args.max_pages, budget)
            if pages_for_term <= 0:
                break
            try:
                new_ids, pages = search_channel_ids(
                    api_key,
                    args.region.upper(),
                    q,
                    pages_for_term,
                    args.order,
                )
            except YouTubeApiError:
                search_stopped_early = True
                print(
                    "Search halted (API error); IDs collected so far are kept.",
                    file=sys.stderr,
                )
                break
            search_pages_used += pages
            for cid in new_ids:
                if cid not in dedup:
                    dedup.add(cid)
                    channel_ids.append(cid)
            print(
                f"query={q!r} pages={pages} ids_total={len(channel_ids)}",
                file=sys.stderr,
            )
            if args.id_checkpoint:
                write_id_checkpoint(args.id_checkpoint, channel_ids)

    if not channel_ids:
        print("No channel IDs from search.", file=sys.stderr)
        sys.exit(0)

    try:
        items = fetch_channel_stats(api_key, channel_ids)
    except YouTubeApiError:
        items = fetch_channel_stats_partial(api_key, channel_ids)
    rows: list[dict[str, Any]] = []

    for row in items:
        stats = row.get("statistics") or {}
        if stats.get("hiddenSubscriberCount"):
            continue
        subs = parse_subscriber_count(stats.get("subscriberCount"))
        if subs is None:
            continue
        if args.min_subs < subs < args.max_subs:
            cid = row["id"]
            snippet = row.get("snippet") or {}
            title = snippet.get("title", "")
            custom = snippet.get("customUrl")
            url = f"https://www.youtube.com/channel/{cid}"
            if custom:
                vanity = custom.lstrip("@")
                url = f"https://www.youtube.com/@{vanity}"
            rows.append(
                {
                    "channel_id": cid,
                    "title": title,
                    "subscribers": subs,
                    "url": url,
                }
            )

    out_path = args.output
    if out_path == "-":
        for r in rows:
            print(json.dumps(r, ensure_ascii=False))
    else:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(
                f, fieldnames=["channel_id", "title", "subscribers", "url"]
            )
            w.writeheader()
            w.writerows(rows)
        extra = ""
        if search_stopped_early:
            extra = " (search ended early due to API error)"
        if args.id_checkpoint and os.path.isfile(args.id_checkpoint):
            extra += f"; ids also in {args.id_checkpoint}"
        print(
            f"search_pages={search_pages_used} unique_ids_scanned={len(channel_ids)} "
            f"matched_band={len(rows)} -> {out_path}{extra}",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
