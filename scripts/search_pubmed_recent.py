#!/usr/bin/env python3
"""Search recent PubMed literature and draft a weekly report."""

from __future__ import annotations

import json
import textwrap
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "research_topic.json"
REPORTS_DIR = ROOT / "reports"
NCBI_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def ncbi_get(endpoint: str, params: dict[str, str]) -> bytes:
    query = urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"{NCBI_BASE}/{endpoint}?{query}", timeout=30) as response:
        return response.read()


def text_of(node: ET.Element | None) -> str:
    if node is None:
        return ""
    return "".join(node.itertext()).strip()


def article_date(article: ET.Element) -> str:
    pub_date = article.find(".//JournalIssue/PubDate")
    if pub_date is None:
        return ""
    year = text_of(pub_date.find("Year"))
    month = text_of(pub_date.find("Month"))
    day = text_of(pub_date.find("Day"))
    return " ".join(part for part in [year, month, day] if part)


def parse_articles(xml_bytes: bytes) -> list[dict[str, Any]]:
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
            if not section_text:
                continue
            label = node.attrib.get("Label", "")
            abstract_sections.append({"label": label, "text": section_text})
            abstract_parts.append(section_text)
        abstract = "\n".join(part for part in abstract_parts if part)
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
                "pmid": pmid,
                "title": title,
                "journal": journal,
                "date": article_date(article),
                "authors": authors,
                "doi": doi,
                "abstract": abstract,
                "abstract_sections": abstract_sections,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
            }
        )
    return articles


def search_pubmed(query: str, start_date: date, end_date: date, max_results: int) -> list[str]:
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
    data = json.loads(payload.decode("utf-8"))
    return data.get("esearchresult", {}).get("idlist", [])


def fetch_pubmed(pmids: list[str]) -> list[dict[str, Any]]:
    if not pmids:
        return []
    xml_bytes = ncbi_get(
        "efetch.fcgi",
        {
            "db": "pubmed",
            "id": ",".join(pmids),
            "retmode": "xml",
        },
    )
    return parse_articles(xml_bytes)


def is_high_impact(article: dict[str, Any], journals: list[str]) -> bool:
    def normalize(value: str) -> str:
        cleaned = "".join(char.casefold() if char.isalnum() else " " for char in value)
        words = cleaned.split()
        if words and words[0] == "the":
            words = words[1:]
        return " ".join(words)

    journal = normalize(article["journal"])
    targets = {normalize(target) for target in journals}
    return journal in targets


def compact_summary(article: dict[str, Any]) -> dict[str, str]:
    abstract = article["abstract"]
    sections = article.get("abstract_sections", [])
    if not abstract:
        return {
            "method": "No abstract available in PubMed.",
            "result": "No result summary available in PubMed.",
        }

    method_labels = ("method", "methods", "material", "study design")
    result_labels = ("result", "results", "finding", "findings", "conclusion", "conclusions")
    method = next(
        (
            section["text"]
            for section in sections
            if any(label in section.get("label", "").casefold() for label in method_labels)
        ),
        "",
    )
    result = next(
        (
            section["text"]
            for section in sections
            if any(label in section.get("label", "").casefold() for label in result_labels)
        ),
        "",
    )

    sentences = [part.strip() for part in abstract.replace("\n", " ").split(". ") if part.strip()]
    method_terms = ("method", "we used", "we performed", "study", "cohort", "analysis", "model")
    result_terms = ("result", "found", "associated", "increased", "decreased", "improved", "identified")

    if not method:
        method = next(
            (s for s in sentences if any(term in s.casefold() for term in method_terms)),
            sentences[0],
        )
    if not result:
        result = next(
            (s for s in sentences if any(term in s.casefold() for term in result_terms)),
            sentences[-1],
        )

    return {
        "method": textwrap.shorten(method, width=420, placeholder="..."),
        "result": textwrap.shorten(result, width=420, placeholder="..."),
    }


def report_markdown(
    config: dict[str, Any],
    articles: list[dict[str, Any]],
    high_impact: list[dict[str, Any]],
    start_date: date,
    end_date: date,
) -> str:
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [
        f"# Weekly Literature Report: {config['name']}",
        "",
        f"Generated: {generated}",
        f"Search window: {start_date.isoformat()} to {end_date.isoformat()}",
        f"Total PubMed hits: {len(articles)}",
        f"High-impact shortlist: {len(high_impact)}",
        "",
        "## High-impact shortlist",
        "",
    ]

    if not high_impact:
        lines.append("No high-impact journal matches found in this window.")
    else:
        for index, article in enumerate(high_impact, start=1):
            summary = compact_summary(article)
            authors = ", ".join(article["authors"][:4])
            if len(article["authors"]) > 4:
                authors += ", et al."
            lines.extend(
                [
                    f"### {index}. {article['title']}",
                    f"- Journal: {article['journal']} ({article['date']})",
                    f"- Authors: {authors or 'Not available'}",
                    f"- PMID: {article['pmid']}",
                    f"- DOI: {article['doi'] or 'Not available'}",
                    f"- Link: {article['url']}",
                    f"- Methods: {summary['method']}",
                    f"- Results: {summary['result']}",
                    "",
                ]
            )

    lines.extend(["## Full PubMed hits", ""])
    for article in articles:
        lines.append(f"- {article['title']} — {article['journal']} — {article['url']}")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    end_date = date.today()
    start_date = end_date - timedelta(days=14)

    pmids = search_pubmed(config["pubmed_query"], start_date, end_date, max_results=50)
    articles = fetch_pubmed(pmids)
    high_impact = [
        article for article in articles if is_high_impact(article, config["high_impact_journals"])
    ]

    REPORTS_DIR.mkdir(exist_ok=True)
    report_path = REPORTS_DIR / f"weekly_report_{end_date.isoformat()}.md"
    report_path.write_text(
        report_markdown(config, articles, high_impact, start_date, end_date),
        encoding="utf-8",
    )

    print(f"Found {len(articles)} PubMed hits; {len(high_impact)} high-impact matches.")
    print(f"Wrote {report_path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
