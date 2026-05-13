#!/usr/bin/env python3
"""Mark a paper as liked or ignored for future literature radar ranking."""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FEEDBACK_PATH = ROOT / "paper_feedback.csv"


def read_rows() -> list[dict[str, str]]:
    if not FEEDBACK_PATH.exists():
        return []
    with FEEDBACK_PATH.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_rows(rows: list[dict[str, str]]) -> None:
    with FEEDBACK_PATH.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["pmid", "doi", "title", "feedback", "notes", "updated_at"],
        )
        writer.writeheader()
        writer.writerows(rows)


def same_paper(row: dict[str, str], pmid: str, doi: str, title: str) -> bool:
    return bool(
        (pmid and row.get("pmid") == pmid)
        or (doi and row.get("doi", "").casefold() == doi.casefold())
        or (title and row.get("title", "").casefold() == title.casefold())
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--feedback", choices=["liked", "ignored"], required=True)
    parser.add_argument("--pmid", default="")
    parser.add_argument("--doi", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--notes", default="")
    args = parser.parse_args()

    if not any([args.pmid, args.doi, args.title]):
        parser.error("Provide at least one of --pmid, --doi, or --title.")

    rows = read_rows()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated = False
    for row in rows:
        if same_paper(row, args.pmid, args.doi, args.title):
            row.update(
                {
                    "pmid": args.pmid or row.get("pmid", ""),
                    "doi": args.doi or row.get("doi", ""),
                    "title": args.title or row.get("title", ""),
                    "feedback": args.feedback,
                    "notes": args.notes or row.get("notes", ""),
                    "updated_at": now,
                }
            )
            updated = True
            break

    if not updated:
        rows.append(
            {
                "pmid": args.pmid,
                "doi": args.doi,
                "title": args.title,
                "feedback": args.feedback,
                "notes": args.notes,
                "updated_at": now,
            }
        )

    write_rows(rows)
    print(f"Marked paper as {args.feedback} in {FEEDBACK_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

