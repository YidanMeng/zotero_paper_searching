#!/usr/bin/env python3
"""List Zotero collections for the configured user.

Reads ZOTERO_API_KEY and ZOTERO_USER_ID from the environment, or from a local
.env.local file in the project root.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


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


def main() -> int:
    load_local_env()

    api_key = os.environ.get("ZOTERO_API_KEY")
    user_id = os.environ.get("ZOTERO_USER_ID")

    if not api_key or not user_id:
        print(
            "Missing ZOTERO_API_KEY or ZOTERO_USER_ID. Add them to .env.local first.",
            file=sys.stderr,
        )
        return 2

    url = f"https://api.zotero.org/users/{user_id}/collections?limit=100"
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Zotero-API-Version": "3",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            collections = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        print(f"Zotero API returned HTTP {exc.code}: {exc.reason}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"Could not reach Zotero API: {exc.reason}", file=sys.stderr)
        return 1

    if not collections:
        print("No collections found.")
        return 0

    print("key\tname\titems")
    for collection in collections:
        data = collection.get("data", {})
        meta = collection.get("meta", {})
        print(
            f"{data.get('key', '')}\t"
            f"{data.get('name', '')}\t"
            f"{meta.get('numItems', 0)}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

