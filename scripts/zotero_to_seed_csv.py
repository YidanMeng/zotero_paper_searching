#!/usr/bin/env python3
"""Export the configured Zotero collection to seed_papers.csv."""

from __future__ import annotations

import csv
import json
import os
import sys
import urllib.error
from pathlib import Path

from fetch_zotero_collection import creator_names, load_local_env, zotero_get


ROOT = Path(__file__).resolve().parents[1]
SEED_PATH = ROOT / "seed_papers.csv"
LOCAL_CACHE_PATH = ROOT / "data" / "zotero_collection.json"


def write_seed_csv(items: list[dict]) -> int:
    with SEED_PATH.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["title", "abstract", "tags", "user_priority"],
        )
        writer.writeheader()
        written = 0
        for item in items:
            data = item.get("data", {})
            title = data.get("title", "").strip()
            if not title:
                continue
            tags = [tag.get("tag", "") for tag in data.get("tags", []) if tag.get("tag")]
            if not tags:
                item_type = data.get("itemType", "")
                journal = data.get("publicationTitle", "")
                authors = creator_names(data.get("creators", [])[:2])
                tags = [value for value in [item_type, journal, authors] if value]
            writer.writerow(
                {
                    "title": title,
                    "abstract": data.get("abstractNote", "").strip(),
                    "tags": "; ".join(tags),
                    "user_priority": "3",
                }
            )
            written += 1
    return written


def main() -> int:
    load_local_env()
    required = ["ZOTERO_API_KEY", "ZOTERO_USER_ID", "ZOTERO_COLLECTION_KEY"]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        print(f"Missing required config: {', '.join(missing)}", file=sys.stderr)
        return 2

    collection_key = os.environ["ZOTERO_COLLECTION_KEY"]
    try:
        collection = zotero_get(f"collections/{collection_key}")
        items = zotero_get(
            f"collections/{collection_key}/items/top",
            {"limit": "100", "include": "data"},
        )
    except urllib.error.HTTPError as exc:
        print(f"Zotero API returned HTTP {exc.code}: {exc.reason}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        if not LOCAL_CACHE_PATH.exists():
            print(f"Could not reach Zotero API: {exc.reason}", file=sys.stderr)
            return 1
        cached = json.loads(LOCAL_CACHE_PATH.read_text(encoding="utf-8"))
        collection = cached.get("collection", {})
        items = cached.get("items", [])
        written = write_seed_csv(items)
        name = collection.get("data", {}).get("name", collection_key)
        print(
            "Could not reach Zotero API; used cached collection snapshot "
            f"from {LOCAL_CACHE_PATH.relative_to(ROOT)}."
        )
        print(f"Exported {written} Zotero items from {name} to {SEED_PATH.relative_to(ROOT)}")
        return 0

    written = write_seed_csv(items)
    name = collection.get("data", {}).get("name", collection_key)
    print(f"Exported {written} Zotero items from {name} to {SEED_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
