#!/usr/bin/env python3
"""Fetch the configured Zotero collection into local data files."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"


def load_local_env() -> None:
    env_path = ROOT / ".env.local"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def zotero_get(path: str, params: dict[str, str] | None = None) -> Any:
    api_key = os.environ["ZOTERO_API_KEY"]
    user_id = os.environ["ZOTERO_USER_ID"]
    query = urllib.parse.urlencode(params or {})
    url = f"https://api.zotero.org/users/{user_id}/{path}"
    if query:
        url = f"{url}?{query}"

    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Zotero-API-Version": "3",
        },
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def creator_names(creators: list[dict[str, str]]) -> str:
    names = []
    for creator in creators:
        if creator.get("name"):
            names.append(creator["name"])
        else:
            first = creator.get("firstName", "")
            last = creator.get("lastName", "")
            names.append(" ".join(part for part in [first, last] if part))
    return "; ".join(name for name in names if name)


def item_url(data: dict[str, Any]) -> str:
    doi = data.get("DOI")
    if doi:
        return f"https://doi.org/{doi}"
    return data.get("url") or ""


def markdown_for_items(items: list[dict[str, Any]], fetched_at: str) -> str:
    lines = [
        "# Zotero Seed Library",
        "",
        f"Fetched: {fetched_at}",
        "",
    ]

    for index, item in enumerate(items, start=1):
        data = item.get("data", {})
        title = data.get("title") or "(untitled)"
        journal = data.get("publicationTitle") or data.get("proceedingsTitle") or ""
        date = data.get("date") or ""
        doi = data.get("DOI") or ""
        url = item_url(data)
        abstract = data.get("abstractNote") or ""
        authors = creator_names(data.get("creators", []))

        lines.append(f"## {index}. {title}")
        if authors:
            lines.append(f"- Authors: {authors}")
        if journal or date:
            lines.append(f"- Source: {journal} {date}".strip())
        if doi:
            lines.append(f"- DOI: {doi}")
        if url:
            lines.append(f"- Link: {url}")
        if abstract:
            lines.extend(["", abstract.strip()])
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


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
        print(f"Could not reach Zotero API: {exc.reason}", file=sys.stderr)
        return 1

    DATA_DIR.mkdir(exist_ok=True)
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {
        "fetched_at": fetched_at,
        "collection": collection,
        "items": items,
    }

    json_path = DATA_DIR / "zotero_collection.json"
    md_path = DATA_DIR / "zotero_seed_library.md"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(markdown_for_items(items, fetched_at), encoding="utf-8")

    collection_name = collection.get("data", {}).get("name", collection_key)
    print(f"Fetched {len(items)} Zotero items from {collection_name}.")
    print(f"Wrote {json_path.relative_to(ROOT)}")
    print(f"Wrote {md_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

