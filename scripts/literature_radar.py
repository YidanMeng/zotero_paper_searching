#!/usr/bin/env python3
"""Literature radar for PhD research monitoring.

Inputs:
- seed_papers.csv: title, abstract, tags, user_priority
- paper_feedback.csv: pmid, doi, title, feedback liked|ignored, notes, updated_at
- config/literature_radar.json

Outputs:
- outputs/literature_radar_results.csv
- reports/literature_radar_YYYY-MM-DD.md
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import math
import re
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "literature_radar.json"
SEED_PATH = ROOT / "seed_papers.csv"
FEEDBACK_PATH = ROOT / "paper_feedback.csv"
OUTPUT_DIR = ROOT / "outputs"
REPORT_DIR = ROOT / "reports"
NCBI_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9.+-]*", re.IGNORECASE)
REPORT_IDENTIFIER_RE = re.compile(r"^- (PMID|DOI):\s*(.+?)\s*$")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path.parent.mkdir(exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def ncbi_get(endpoint: str, params: dict[str, str]) -> bytes:
    query = urllib.parse.urlencode(params)
    url = f"{NCBI_BASE}/{endpoint}?{query}"
    with urllib.request.urlopen(url, timeout=45) as response:
        return response.read()


def text_of(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return "".join(node.itertext()).strip()


def article_pub_date(article: ET.Element) -> str:
    pub_date = article.find(".//JournalIssue/PubDate")
    if pub_date is None:
        return ""
    return " ".join(
        part
        for part in [
            text_of(pub_date.find("Year")),
            text_of(pub_date.find("Month")),
            text_of(pub_date.find("Day")),
        ]
        if part
    )


def parse_pubmed_articles(xml_bytes: bytes) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_bytes)
    articles = []
    for citation in root.findall(".//PubmedArticle"):
        medline = citation.find("MedlineCitation")
        article = medline.find("Article") if medline is not None else None
        if medline is None or article is None:
            continue

        pmid = text_of(medline.find("PMID"))
        title = text_of(article.find("ArticleTitle"))
        journal = text_of(article.find("./Journal/Title"))
        abstract_sections = []
        abstract_parts = []
        for node in article.findall(".//Abstract/AbstractText"):
            section_text = text_of(node)
            if section_text:
                abstract_sections.append({"label": node.attrib.get("Label", ""), "text": section_text})
                abstract_parts.append(section_text)

        doi = ""
        for article_id in citation.findall(".//ArticleIdList/ArticleId"):
            if article_id.attrib.get("IdType") == "doi":
                doi = text_of(article_id)
                break

        authors = []
        for author in article.findall(".//AuthorList/Author")[:8]:
            collective = text_of(author.find("CollectiveName"))
            if collective:
                authors.append(collective)
                continue
            last = text_of(author.find("LastName"))
            initials = text_of(author.find("Initials"))
            name = " ".join(part for part in [last, initials] if part)
            if name:
                authors.append(name)

        articles.append(
            {
                "source": "PubMed",
                "pmid": pmid,
                "doi": doi,
                "title": title,
                "abstract": "\n".join(abstract_parts),
                "abstract_sections": abstract_sections,
                "journal": journal,
                "publication_date": article_pub_date(article),
                "authors": "; ".join(authors),
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
            }
        )
    return articles


def search_pubmed(query: str, days: int, max_results: int) -> list[dict[str, Any]]:
    end_date = date.today()
    start_date = end_date - timedelta(days=days)
    dated_query = (
        f"({query}) AND "
        f'("{start_date.isoformat()}"[Date - Publication] : '
        f'"{end_date.isoformat()}"[Date - Publication])'
    )
    payload = ncbi_get(
        "esearch.fcgi",
        {
            "db": "pubmed",
            "term": dated_query,
            "retmode": "json",
            "retmax": str(max_results),
            "sort": "pub date",
        },
    )
    ids = json.loads(payload.decode("utf-8")).get("esearchresult", {}).get("idlist", [])
    if not ids:
        return []
    xml_bytes = ncbi_get(
        "efetch.fcgi",
        {
            "db": "pubmed",
            "id": ",".join(ids),
            "retmode": "xml",
        },
    )
    return parse_pubmed_articles(xml_bytes)


def text_blob(row: dict[str, Any]) -> str:
    return " ".join(
        str(row.get(field, ""))
        for field in ["title", "abstract", "tags", "journal", "authors"]
    )


def tokenize(text: str) -> list[str]:
    return [token.casefold() for token in TOKEN_RE.findall(text)]


def hash_embedding(text: str, dimensions: int = 512) -> list[float]:
    vector = [0.0] * dimensions
    tokens = tokenize(text)
    counts = Counter(tokens)
    for token, count in counts.items():
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[bucket] += sign * (1.0 + math.log(count))
    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        vector = [value / norm for value in vector]
    return vector


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right:
        return 0.0
    return sum(a * b for a, b in zip(left, right))


def safe_float(value: str, default: float = 1.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def seed_embeddings(seed_rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    seeds = []
    for row in seed_rows:
        blob = text_blob(row)
        if not blob.strip():
            continue
        seeds.append(
            {
                "title": row.get("title", ""),
                "priority": safe_float(row.get("user_priority", "1"), 1.0),
                "embedding": hash_embedding(blob),
            }
        )
    return seeds


def seed_similarity(article: dict[str, Any], seeds: list[dict[str, Any]]) -> tuple[float, float, str]:
    if not seeds:
        return 0.0, 0.0, ""
    article_embedding = hash_embedding(text_blob(article))
    sims = [(cosine(article_embedding, seed["embedding"]), seed) for seed in seeds]
    best_sim, best_seed = max(sims, key=lambda item: item[0])
    weighted_total = sum(max(sim, 0.0) * seed["priority"] for sim, seed in sims)
    priority_total = sum(seed["priority"] for _, seed in sims) or 1.0
    return max(best_sim, 0.0), weighted_total / priority_total, best_seed["title"]


def contains_any(text: str, terms: list[str]) -> list[str]:
    folded = text.casefold()
    return [term for term in terms if term.casefold() in folded]


def boolean_filter(article: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    rules = config["boolean_filter"]
    blob = text_blob(article)
    required = {
        group: contains_any(blob, terms)
        for group, terms in rules.get("require_any_group", {}).items()
    }
    preferred = {
        group: contains_any(blob, terms)
        for group, terms in rules.get("prefer_any_group", {}).items()
    }
    exclusions = contains_any(blob, rules.get("exclude_if_any", []))
    missing_required = [group for group, matches in required.items() if not matches]
    has_preferred = any(preferred.values()) if preferred else True
    missing_preferred = rules.get("require_prefer_any_group", False) and not has_preferred
    passes = not missing_required and not missing_preferred and not exclusions
    return {
        "passes_boolean_filter": passes,
        "required_matches": required,
        "preferred_matches": preferred,
        "missing_required_groups": missing_required,
        "missing_preferred_group": missing_preferred,
        "exclusion_matches": exclusions,
    }


def profile_score(article: dict[str, Any], config: dict[str, Any]) -> tuple[float, list[str]]:
    blob = text_blob(article)
    weighted = 0.0
    max_weighted = 0.0
    matched_labels = []
    for group, spec in config["profile_terms"].items():
        terms = spec["terms"]
        weight = float(spec["weight"])
        matches = contains_any(blob, terms)
        max_weighted += weight
        if matches:
            weighted += weight * min(1.0, len(matches) / 3.0)
            matched_labels.append(f"{group}: {', '.join(matches[:4])}")
    return (weighted / max_weighted if max_weighted else 0.0), matched_labels


def feedback_maps(feedback_rows: list[dict[str, str]]) -> tuple[set[str], list[dict[str, Any]], list[dict[str, Any]]]:
    ignored_ids = set()
    liked = []
    ignored = []
    for row in feedback_rows:
        status = row.get("feedback", "").strip().casefold()
        if status not in {"liked", "ignored"}:
            continue
        identifier = row.get("pmid") or row.get("doi") or row.get("title")
        if status == "ignored" and identifier:
            ignored_ids.add(identifier.casefold())
        item = {"embedding": hash_embedding(text_blob(row)), "title": row.get("title", "")}
        if status == "liked":
            liked.append(item)
        else:
            ignored.append(item)
    return ignored_ids, liked, ignored


def feedback_score(article: dict[str, Any], liked: list[dict[str, Any]], ignored: list[dict[str, Any]]) -> float:
    embedding = hash_embedding(text_blob(article))
    liked_sim = max([cosine(embedding, item["embedding"]) for item in liked] or [0.0])
    ignored_sim = max([cosine(embedding, item["embedding"]) for item in ignored] or [0.0])
    return max(liked_sim, 0.0) - max(ignored_sim, 0.0)


def article_identifier(article: dict[str, Any]) -> list[str]:
    return [
        str(value).casefold()
        for value in [article.get("pmid"), article.get("doi"), article.get("title")]
        if value
    ]


def normalized_identifiers(*values: Any) -> set[str]:
    return {str(value).strip().casefold() for value in values if str(value).strip()}


def latest_prior_markdown_report(today: date) -> Path | None:
    candidates = sorted(REPORT_DIR.glob("literature_radar_*.md"))
    prior = [path for path in candidates if path.stem != f"literature_radar_{today.isoformat()}"]
    return prior[-1] if prior else None


def previous_result_identifiers(today: date, results_path: Path) -> set[str]:
    identifiers: set[str] = set()
    if results_path.exists():
        for row in read_csv(results_path):
            identifiers.update(normalized_identifiers(row.get("pmid"), row.get("doi"), row.get("title")))

    prior_report = latest_prior_markdown_report(today)
    if prior_report and prior_report.exists():
        current_title = ""
        for line in prior_report.read_text(encoding="utf-8").splitlines():
            if line.startswith("### "):
                current_title = line.split(". ", 1)[1].strip() if ". " in line else ""
                identifiers.update(normalized_identifiers(current_title))
                continue
            match = REPORT_IDENTIFIER_RE.match(line)
            if match:
                value = match.group(2).strip()
                if value.casefold() != "not available":
                    identifiers.update(normalized_identifiers(value))

    return identifiers


def summarize(article: dict[str, Any]) -> dict[str, str]:
    sections = article.get("abstract_sections", [])
    abstract = article.get("abstract", "")
    if not abstract:
        return {
            "objective": "No abstract available.",
            "methods": "No abstract available.",
            "results": "No abstract available.",
            "why_relevant": "Relevance inferred from title and metadata only.",
        }

    def section_by_label(labels: tuple[str, ...]) -> str:
        return next(
            (
                section["text"]
                for section in sections
                if any(label in section.get("label", "").casefold() for label in labels)
            ),
            "",
        )

    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", abstract) if part.strip()]
    objective = section_by_label(("background", "objective", "aim", "purpose")) or sentences[0]
    methods = section_by_label(("method", "methods", "material", "design")) or next(
        (s for s in sentences if contains_any(s, ["cohort", "analysis", "model", "sequencing", "study"])),
        sentences[0],
    )
    results = section_by_label(("result", "results", "finding", "findings")) or next(
        (s for s in sentences if contains_any(s, ["found", "associated", "increased", "decreased", "identified"])),
        sentences[-1],
    )
    why_relevant = "Matches the radar profile through: " + "; ".join(
        article.get("profile_matches", [])[:3]
    )
    return {
        "objective": textwrap.shorten(objective, width=420, placeholder="..."),
        "methods": textwrap.shorten(methods, width=420, placeholder="..."),
        "results": textwrap.shorten(results, width=420, placeholder="..."),
        "why_relevant": textwrap.shorten(why_relevant, width=420, placeholder="..."),
    }


def rank_articles(
    articles: list[dict[str, Any]],
    seeds: list[dict[str, Any]],
    feedback_rows: list[dict[str, str]],
    config: dict[str, Any],
    seen_identifiers: set[str] | None = None,
) -> list[dict[str, Any]]:
    ignored_ids, liked_feedback, ignored_feedback = feedback_maps(feedback_rows)
    weights = config["ranking_weights"]
    seen_identifiers = seen_identifiers or set()
    ranked = []
    for article in articles:
        if any(identifier in seen_identifiers for identifier in article_identifier(article)):
            continue
        screen = boolean_filter(article, config)
        exact_ignored = any(identifier in ignored_ids for identifier in article_identifier(article))
        if config["feedback"].get("hide_exact_ignored", True) and exact_ignored:
            continue
        if not screen["passes_boolean_filter"]:
            continue

        p_score, profile_matches = profile_score(article, config)
        best_seed_sim, priority_seed_sim, nearest_seed = seed_similarity(article, seeds)
        f_score = feedback_score(article, liked_feedback, ignored_feedback)
        score = (
            weights["profile_score"] * p_score
            + weights["seed_similarity"] * best_seed_sim
            + weights["seed_priority_similarity"] * priority_seed_sim
            + weights["feedback_similarity"] * f_score
        )
        score += config["feedback"]["liked_boost"] * max(f_score, 0.0)
        score -= config["feedback"]["ignored_penalty"] * max(-f_score, 0.0)

        item = dict(article)
        item["profile_score"] = round(p_score, 4)
        item["seed_similarity"] = round(best_seed_sim, 4)
        item["priority_seed_similarity"] = round(priority_seed_sim, 4)
        item["feedback_score"] = round(f_score, 4)
        item["radar_score"] = round(score, 4)
        item["nearest_seed_title"] = nearest_seed
        item["profile_matches"] = profile_matches
        item["boolean_matches"] = screen
        item["summary"] = summarize(item)
        ranked.append(item)

    ranked.sort(key=lambda item: item["radar_score"], reverse=True)
    return ranked


def markdown_report(ranked: list[dict[str, Any]], config: dict[str, Any], days: int, top_n: int) -> str:
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        f"# Literature Radar: {config['profile_name']}",
        "",
        f"Generated: {generated}",
        f"Search window: last {days} days",
        f"Ranked papers after Boolean filtering: {len(ranked)}",
        "",
        "## Top-ranked papers",
        "",
    ]
    if not ranked:
        lines.append("No papers matched the current radar settings.")
        return "\n".join(lines) + "\n"

    for index, article in enumerate(ranked[:top_n], start=1):
        summary = article["summary"]
        lines.extend(
            [
                f"### {index}. {article['title']}",
                f"- Score: {article['radar_score']} | profile {article['profile_score']} | seed similarity {article['seed_similarity']} | feedback {article['feedback_score']}",
                f"- Source: {article['journal']} ({article['publication_date']})",
                f"- Authors: {article['authors'] or 'Not available'}",
                f"- PMID: {article['pmid'] or 'Not available'}",
                f"- DOI: {article['doi'] or 'Not available'}",
                f"- Link: {article['url']}",
                f"- Nearest seed: {article['nearest_seed_title'] or 'Not available'}",
                f"- Matched profile: {'; '.join(article['profile_matches']) or 'Not available'}",
                f"- Objective: {summary['objective']}",
                f"- Methods: {summary['methods']}",
                f"- Results: {summary['results']}",
                f"- Why relevant: {summary['why_relevant']}",
                "",
            ]
        )
    lines.extend(
        [
            "## Feedback workflow",
            "",
            "To tune future ranking, edit `paper_feedback.csv` and set `feedback` to `liked` or `ignored` for a paper using PMID, DOI, or title.",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def csv_rows(ranked: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for article in ranked:
        summary = article["summary"]
        rows.append(
            {
                "radar_score": article["radar_score"],
                "profile_score": article["profile_score"],
                "seed_similarity": article["seed_similarity"],
                "priority_seed_similarity": article["priority_seed_similarity"],
                "feedback_score": article["feedback_score"],
                "source": article["source"],
                "pmid": article["pmid"],
                "doi": article["doi"],
                "title": article["title"],
                "journal": article["journal"],
                "publication_date": article["publication_date"],
                "authors": article["authors"],
                "url": article["url"],
                "nearest_seed_title": article["nearest_seed_title"],
                "profile_matches": " | ".join(article["profile_matches"]),
                "objective": summary["objective"],
                "methods": summary["methods"],
                "results": summary["results"],
                "why_relevant": summary["why_relevant"],
            }
        )
    return rows


def write_html_report(ranked: list[dict[str, Any]], config: dict[str, Any], days: int, top_n: int) -> Path:
    path = REPORT_DIR / f"literature_radar_{date.today().isoformat()}.html"
    rows = []
    for index, article in enumerate(ranked[:top_n], start=1):
        summary = article["summary"]
        rows.append(
            f"""
            <article class="paper">
              <div class="rank">#{index}</div>
              <div>
                <h2>{html.escape(article['title'])}</h2>
                <p class="meta">Score {article['radar_score']} · {html.escape(article['journal'])} · {html.escape(article['publication_date'])}</p>
                <p><a href="{html.escape(article['url'])}">PubMed</a>{' · DOI ' + html.escape(article['doi']) if article['doi'] else ''}</p>
                <dl>
                  <dt>Nearest seed</dt><dd>{html.escape(article['nearest_seed_title'] or 'Not available')}</dd>
                  <dt>Methods</dt><dd>{html.escape(summary['methods'])}</dd>
                  <dt>Results</dt><dd>{html.escape(summary['results'])}</dd>
                  <dt>Why relevant</dt><dd>{html.escape(summary['why_relevant'])}</dd>
                </dl>
              </div>
            </article>
            """
        )
    html_doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Literature Radar</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; color: #172026; background: #f7f8f8; }}
    header {{ background: #ffffff; border-bottom: 1px solid #d8dee4; padding: 28px max(24px, calc((100vw - 1040px) / 2)); }}
    main {{ max-width: 1040px; margin: 0 auto; padding: 24px; }}
    h1 {{ margin: 0 0 8px; font-size: 28px; }}
    h2 {{ margin: 0 0 6px; font-size: 18px; }}
    .subtle, .meta {{ color: #5f6b76; }}
    .paper {{ display: grid; grid-template-columns: 48px 1fr; gap: 16px; background: #fff; border: 1px solid #d8dee4; border-radius: 8px; padding: 18px; margin-bottom: 14px; }}
    .rank {{ font-weight: 700; color: #245b52; }}
    dl {{ display: grid; grid-template-columns: 120px 1fr; gap: 8px 16px; }}
    dt {{ color: #5f6b76; font-weight: 700; }}
    dd {{ margin: 0; }}
    a {{ color: #0b5cad; }}
  </style>
</head>
<body>
  <header>
    <h1>{html.escape(config['profile_name'])}</h1>
    <div class="subtle">Last {days} days · {len(ranked)} ranked papers · generated {html.escape(datetime.now().isoformat(timespec='seconds'))}</div>
  </header>
  <main>
    {''.join(rows) if rows else '<p>No papers matched the current radar settings.</p>'}
  </main>
</body>
</html>
"""
    REPORT_DIR.mkdir(exist_ok=True)
    path.write_text(html_doc, encoding="utf-8")
    return path


def write_failure_artifacts(config: dict[str, Any], days: int, reason: str) -> tuple[Path, Path]:
    OUTPUT_DIR.mkdir(exist_ok=True)
    REPORT_DIR.mkdir(exist_ok=True)
    results_path = OUTPUT_DIR / "literature_radar_results.csv"
    report_path = REPORT_DIR / f"literature_radar_{date.today().isoformat()}.md"
    html_path = REPORT_DIR / f"literature_radar_{date.today().isoformat()}.html"

    write_csv(
        results_path,
        [],
        [
            "radar_score",
            "profile_score",
            "seed_similarity",
            "priority_seed_similarity",
            "feedback_score",
            "source",
            "pmid",
            "doi",
            "title",
            "journal",
            "publication_date",
            "authors",
            "url",
            "nearest_seed_title",
            "profile_matches",
            "objective",
            "methods",
            "results",
            "why_relevant",
        ],
    )
    report_path.write_text(
        "\n".join(
            [
                f"# Literature Radar: {config['profile_name']}",
                "",
                f"Generated: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
                f"Search window: last {days} days",
                "",
                "## Run status",
                "",
                "PubMed retrieval failed in this environment, so no new papers were ranked.",
                f"Reason: {reason}",
                "",
                "## Top-ranked papers",
                "",
                "No papers matched because candidate retrieval did not complete.",
                "",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    html_path.write_text(
        f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Literature Radar</title>
</head>
<body>
  <h1>{html.escape(config['profile_name'])}</h1>
  <p>Last {days} days</p>
  <p>PubMed retrieval failed in this environment, so no new papers were ranked.</p>
  <p>Reason: {html.escape(reason)}</p>
</body>
</html>
""",
        encoding="utf-8",
    )
    return results_path, report_path, html_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--top-n", type=int, default=None)
    parser.add_argument("--skip-html", action="store_true")
    args = parser.parse_args()

    config = read_json(CONFIG_PATH)
    top_n = args.top_n or int(config.get("report_top_n", 25))
    seeds = seed_embeddings(read_csv(SEED_PATH))
    feedback_rows = read_csv(FEEDBACK_PATH)
    try:
        articles = search_pubmed(config["pubmed_query"], args.days, int(config["max_pubmed_results"]))
    except urllib.error.URLError as exc:
        results_path, report_path, html_path = write_failure_artifacts(config, args.days, str(exc.reason))
        print("PubMed retrieval failed; wrote failure artifacts instead of ranked results.")
        print(f"Wrote {results_path.relative_to(ROOT)}")
        print(f"Wrote {report_path.relative_to(ROOT)}")
        print(f"Wrote {html_path.relative_to(ROOT)}")
        return 1

    OUTPUT_DIR.mkdir(exist_ok=True)
    REPORT_DIR.mkdir(exist_ok=True)
    results_path = OUTPUT_DIR / "literature_radar_results.csv"
    seen_identifiers = previous_result_identifiers(date.today(), results_path)
    ranked = rank_articles(articles, seeds, feedback_rows, config, seen_identifiers=seen_identifiers)
    report_path = REPORT_DIR / f"literature_radar_{date.today().isoformat()}.md"
    write_csv(
        results_path,
        csv_rows(ranked),
        [
            "radar_score",
            "profile_score",
            "seed_similarity",
            "priority_seed_similarity",
            "feedback_score",
            "source",
            "pmid",
            "doi",
            "title",
            "journal",
            "publication_date",
            "authors",
            "url",
            "nearest_seed_title",
            "profile_matches",
            "objective",
            "methods",
            "results",
            "why_relevant",
        ],
    )
    report_path.write_text(markdown_report(ranked, config, args.days, top_n), encoding="utf-8")
    html_path = None if args.skip_html else write_html_report(ranked, config, args.days, top_n)

    print(f"PubMed candidates retrieved: {len(articles)}")
    print(f"Excluded previously seen papers: {len(seen_identifiers)}")
    print(f"Ranked after Boolean filter: {len(ranked)}")
    print(f"Wrote {results_path.relative_to(ROOT)}")
    print(f"Wrote {report_path.relative_to(ROOT)}")
    if html_path:
        print(f"Wrote {html_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
