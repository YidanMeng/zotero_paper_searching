# Zotero Literature Report Setup

## Local Zotero configuration

Create `.env.local` in this folder:

```bash
ZOTERO_API_KEY=your_read_only_key
ZOTERO_USER_ID=your_user_id
ZOTERO_COLLECTION_KEY=your_zotero_collection_id
```

Then list your Zotero collections:

```bash
python3 scripts/list_zotero_collections.py
```

Copy the `key` for the collection you want to monitor into
`ZOTERO_COLLECTION_KEY`.

Fetch the configured collection:

```bash
python3 scripts/fetch_zotero_collection.py
```

This writes:

- `data/zotero_collection.json`
- `data/zotero_seed_library.md`

Generate a recent PubMed report draft:

```bash
python3 scripts/search_pubmed_recent.py
```

This writes `reports/weekly_report_YYYY-MM-DD.md`.

## Literature radar

Refresh seed papers from the Zotero `Codex` collection:

```bash
python3 scripts/zotero_to_seed_csv.py
```

Run the radar over the last 30 days of PubMed:

```bash
python3 scripts/literature_radar.py --days 30
```

Main inputs:

- `seed_papers.csv`: seed titles, abstracts, tags, and `user_priority`
- `config/literature_radar.json`: research profile, Boolean filter, and ranking weights
- `paper_feedback.csv`: papers marked as `liked` or `ignored`

Outputs:

- `outputs/literature_radar_results.csv`
- `reports/literature_radar_YYYY-MM-DD.md`
- `reports/literature_radar_YYYY-MM-DD.html`

Mark feedback for future ranking:

```bash
python3 scripts/mark_feedback.py --feedback liked --pmid 42104487 --notes "Relevant human severe asthma genetics"
python3 scripts/mark_feedback.py --feedback ignored --pmid 42112831 --notes "Coronavirus methods paper, not relevant"
```

The current embedding implementation is a local hashed text embedding, so the
pipeline works without paid APIs. If you later want semantic embeddings from
OpenAI or another provider, add that as a replacement for `hash_embedding()` in
`scripts/literature_radar.py`.
