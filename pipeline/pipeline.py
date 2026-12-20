#!/usr/bin/env python3
"""
RC Indexing Pipeline
====================
Fetches all published expositions from the Research Catalogue,
extracts plain text from every text tool on every page,
generates vector embeddings, extracts structured metadata via Claude,
and stores everything in Supabase/pgvector.

Usage
-----
  # First run: index + extract everything
  python pipeline.py

  # Skip already-indexed expositions (safe to run repeatedly)
  python pipeline.py

  # Force re-index + re-extract everything
  python pipeline.py --force

  # Only run extraction on expositions not yet extracted (no re-embedding)
  python pipeline.py --extract-only

  # Test with a small batch first
  python pipeline.py --limit 20

Environment variables (see .env.example)
-----------------------------------------
  OPENAI_API_KEY       — for embeddings
  ANTHROPIC_API_KEY    — for metadata extraction (optional; skipped if absent)
  SUPABASE_URL
  SUPABASE_SERVICE_KEY
"""

import os
import re
import sys
import time
import json
import logging
import argparse
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

import requests
from dotenv import load_dotenv
from openai import OpenAI
from supabase import create_client, Client

load_dotenv()

try:
    from langdetect import detect as _langdetect, LangDetectException
    LANGDETECT = True
except ImportError:
    LANGDETECT = False

def detect_language(text: str) -> Optional[str]:
    if not LANGDETECT or not text or len(text) < 40:
        return None
    try:
        return _langdetect(text)
    except Exception:
        return None

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

RC_INTERNAL_URL  = "https://map.rcdata.org/internal_research.json"
RC_EXPO_JSON_URL = "https://map.rcdata.org/rcjson/expo"
REQUEST_DELAY    = 1.0    # seconds between RC API fetches
CLAUDE_DELAY     = 0.5    # seconds between Claude API calls
CHUNK_SIZE       = 6000
CHUNK_OVERLAP    = 400
EMBED_MODEL      = "text-embedding-3-small"
EMBED_DIMS       = 1536
EMBED_BATCH      = 100
# Sonnet 4.6 is the decided extraction model (Haiku under-calibrated, Opus
# over-strict). Kept pinned so new works are coded by the same model as the
# 889 peer-reviewed set; changing it would mix codings in the analytics.
EXTRACTION_MODEL = "claude-sonnet-4-6"
EXTRACT_TEXT_MAX = 6000  # chars of body text sent to Claude for extraction

# ── Inclusion scope: peer-reviewed artistic-research journals ──────────────────
# The corpus mixes full peer-reviewed expositions with MA-thesis PDF dumps,
# conference documentation, and works-in-progress. For analysis we restrict to
# expositions published in a peer-reviewed journal. Each venue is matched by a
# DISTINCTIVE lowercase phrase against the exposition's `published_in` names, so
# minor title variants ("(JAR)", punctuation) still match without false hits.
PEER_REVIEWED_VENUE_PHRASES = [
    "sonic studies",                              # Journal of Sonic Studies
    "journal for artistic research",              # Journal for Artistic Research (JAR)
    "ruukku",                                     # RUUKKU – Studies in Artistic Research
    "nordic journal for artistic research",       # VIS – Nordic Journal for Artistic Research
    "journal of research in art, design and society",  # HUB
    "arteacta",                                   # ArteActa
]

def is_peer_reviewed(published_in) -> bool:
    """True if any of the exposition's venue names is a peer-reviewed journal."""
    if not published_in:
        return False
    names = published_in if isinstance(published_in, (list, tuple)) else [published_in]
    for name in names:
        if isinstance(name, dict):            # RC master-list form: {"name": ...}
            name = name.get("name", "")
        low = (name or "").lower()
        if any(phrase in low for phrase in PEER_REVIEWED_VENUE_PHRASES):
            return True
    return False

# ── Clients ───────────────────────────────────────────────────────────────────

def get_clients():
    missing = [v for v in ("OPENAI_API_KEY", "SUPABASE_URL", "SUPABASE_SERVICE_KEY")
               if not os.environ.get(v)]
    if missing:
        log.error("Missing environment variables: %s", ", ".join(missing))
        sys.exit(1)

    openai_client   = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    supabase_client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])

    anthropic_client = None
    if os.environ.get("ANTHROPIC_API_KEY"):
        try:
            import anthropic
            anthropic_client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
            log.info("Anthropic client ready — metadata extraction enabled")
        except ImportError:
            log.warning("anthropic package not installed — metadata extraction disabled")
    else:
        log.warning("ANTHROPIC_API_KEY not set — metadata extraction will be skipped")

    return openai_client, supabase_client, anthropic_client

# ── HTML text extraction ──────────────────────────────────────────────────────

class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str):
        t = data.strip()
        if t:
            self._parts.append(t)

    def result(self) -> str:
        return " ".join(self._parts)


def strip_html(html: str) -> str:
    if not html:
        return ""
    p = _TextExtractor()
    p.feed(html)
    return p.result()


def extract_pages(data: dict) -> list[dict]:
    """Return [{page_id, text}, …] for every page that has text content."""
    raw_pages = data.get("pages", data.get("tools", {}))
    result = []

    if isinstance(raw_pages, dict):
        items = raw_pages.items()
    elif isinstance(raw_pages, list):
        items = ((p.get("page_id") or p.get("id", i), p) for i, p in enumerate(raw_pages))
    else:
        return result

    for page_id, page in items:
        texts = []
        tools = page.get("tools", page)  # tools nested under "tools" key
        if not isinstance(tools, dict):
            tools = page
        for tool_type in ("tool-text", "tool-simpletext"):
            for tool in tools.get(tool_type, []):
                text = strip_html(tool.get("content", ""))
                if text:
                    texts.append(text)
        if texts:
            result.append({"page_id": int(page_id), "text": "\n\n".join(texts)})

    return result

# ── Text chunking ─────────────────────────────────────────────────────────────

def chunk_text(text: str) -> list[str]:
    if len(text) <= CHUNK_SIZE:
        return [text]
    chunks, start = [], 0
    while start < len(text):
        chunks.append(text[start : start + CHUNK_SIZE])
        start += CHUNK_SIZE - CHUNK_OVERLAP
    return chunks

# ── Embedding ─────────────────────────────────────────────────────────────────

def embed_batch(openai: OpenAI, texts: list[str]) -> list[list[float]]:
    resp = openai.embeddings.create(model=EMBED_MODEL, input=texts)
    return [item.embedding for item in resp.data]


def embed_all(openai: OpenAI, texts: list[str]) -> list[list[float]]:
    embeddings = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i : i + EMBED_BATCH]
        embeddings.extend(embed_batch(openai, batch))
    return embeddings

# ── Metadata helpers ──────────────────────────────────────────────────────────

def author_name(author) -> str:
    if not author:                return "Unknown"
    if isinstance(author, str):   return author
    if isinstance(author, dict):
        if author.get("name"):    return author["name"]
        return f"{author.get('firstName','')} {author.get('lastName','')}".strip()
    return "Unknown"


def expo_url(expo: dict) -> str:
    if expo.get("url"):
        return expo["url"]
    eid = expo.get("id", "")
    dp  = expo.get("default-page", {})
    pid = dp.get("id", "") if isinstance(dp, dict) else ""
    if eid and pid:
        return f"https://www.researchcatalogue.net/view/{eid}/{pid}"
    if eid:
        return f"https://www.researchcatalogue.net/view/{eid}"
    return "https://www.researchcatalogue.net"


def keywords(expo: dict) -> list[str]:
    kw = expo.get("keywords", [])
    if isinstance(kw, str):
        return [k.strip() for k in kw.split(",") if k.strip()]
    return kw if isinstance(kw, list) else []

# ── Network ───────────────────────────────────────────────────────────────────

def fetch_internal_research() -> list[dict]:
    log.info("Fetching master exposition list from %s", RC_INTERNAL_URL)
    r = requests.get(RC_INTERNAL_URL, timeout=30)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, list):
        return data
    return data.get("expositions", data.get("results", []))


# Sentinel distinguishing a definitive 404 (exposition gone from RC) from a
# transient fetch failure (timeout, DNS) — only the former marks `unavailable`.
NOT_FOUND = object()


def fetch_expo_json(expo_id: int):
    url = f"{RC_EXPO_JSON_URL}/{expo_id}"
    try:
        r = requests.get(url, timeout=30)
        if r.status_code == 404:
            log.warning("  404 for exposition %d", expo_id)
            return NOT_FOUND
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.error("  Failed to fetch %d: %s", expo_id, e)
        return None


def mark_unavailable(sb: Client, expo_id: int):
    """An exposition whose content 404s on RC has been withdrawn or unpublished
    by its author. Flag it (so it is excluded from pending-extraction counts and
    skipped by later runs) AND purge what we hold of its content: searchable
    chunks, image descriptions/OCR, and the author/title/abstract and free-text
    extractions. Kept: the id, the flag, venue/date/language and the categorical
    codes, so aggregate statistics don't shift silently and can report "N
    withdrawn". Re-indexing with --force restores everything if the work returns.
    See docs/gdpr-review.md §2."""
    blank = {"unavailable": True, "title": "", "author": "", "abstract": "",
             "keywords": []}
    for k in STANDARD_TEXT_KEYS:
        blank[k] = None
    for k in STANDARD_NESTED_KEYS:
        blank[k] = None
    try:
        sb.table("expositions").update(blank).eq("id", expo_id).execute()
        sb.table("exposition_chunks").delete().eq("exposition_id", expo_id).execute()
        try:
            sb.table("exposition_media").delete().eq("exposition_id", expo_id).execute()
        except Exception as e:   # table absent in older deployments
            log.debug("  exposition_media purge skipped for %d: %s", expo_id, e)
        log.info("  Marked %d unavailable (404 from RC) and purged its content", expo_id)
    except Exception as e:
        log.warning("  Could not mark/purge %d: %s", expo_id, e)


def sweep_withdrawn(sb: Client, master_ids: Optional[set] = None,
                    check_missing: bool = True):
    """Catch works withdrawn AFTER they were indexed (the normal run skips
    already-indexed ids, so it would never notice).

    1. Re-purge every row already flagged `unavailable` (idempotent; also the
       one-off cleanup for rows flagged before purging existed).
    2. If `master_ids` is given: indexed ids no longer in RC's master list are
       re-checked one by one, and purged only on a definitive 404, so a
       truncated or glitchy master list can never cause a mass purge.
    """
    rows = fetch_all_expositions_from_db(sb, "id,unavailable")
    flagged = [r["id"] for r in rows if r.get("unavailable")]
    for expo_id in flagged:
        mark_unavailable(sb, expo_id)
    log.info("Withdrawn sweep: re-purged %d flagged row(s)", len(flagged))

    if not (check_missing and master_ids):
        return
    if len(master_ids) < 0.9 * len(rows):
        log.warning("Withdrawn sweep: master list (%d) is much smaller than the DB "
                    "(%d) — skipping the missing-id check this run",
                    len(master_ids), len(rows))
        return
    missing = [r["id"] for r in rows
               if not r.get("unavailable") and r["id"] not in master_ids]
    purged = 0
    for expo_id in missing:
        if fetch_expo_json(expo_id) is NOT_FOUND:
            mark_unavailable(sb, expo_id)
            purged += 1
        time.sleep(REQUEST_DELAY)
    log.info("Withdrawn sweep: %d indexed id(s) not in master list, %d confirmed "
             "404 and purged", len(missing), purged)

# ── Schema loading ────────────────────────────────────────────────────────────

def load_schema(sb: Optional[Client] = None) -> dict:
    """Load the extraction schema.

    The core schema (system prompt, array/text/nested dimensions) ALWAYS comes
    from the local, versioned `extraction_schema.json`. From the copy stored in
    Supabase `pipeline_config.extraction_schema` only `custom_dimensions` are
    merged in (those are what the app's schema builder adds).

    Why: the stored copy used to win outright, and the schema builder can save
    an outdated core (its fallback was the v1 schema). Every extraction run would
    then silently code with the v1 vocabulary. See docs/gdpr-review.md §3."""
    local = Path(__file__).parent / "extraction_schema.json"
    if not local.exists():
        log.error("No extraction schema found — create pipeline/extraction_schema.json")
        sys.exit(1)
    with open(local) as f:
        schema = json.load(f)
    log.info("Loaded core extraction schema v%s from %s",
             schema.get("version", "?"), local)

    if sb:
        try:
            r = sb.table("pipeline_config").select("value").eq("key", "extraction_schema").execute()
            stored = r.data[0]["value"] if r.data else None
            if stored:
                core_keys = {d["key"] for k in ("array_dimensions", "text_dimensions")
                             for d in schema.get(k, [])} | set(schema.get("nested_dimensions", {}))
                custom = [d for d in stored.get("custom_dimensions", [])
                          if d.get("key") and d["key"] not in core_keys]
                schema["custom_dimensions"] = custom
                if stored.get("array_dimensions"):
                    log.warning("Stored schema in Supabase carries its own core (v%s) — "
                                "IGNORED; using local core v%s and merging %d stored "
                                "custom dimension(s). The next schema-builder save "
                                "drops the stale core.",
                                stored.get("version", "?"), schema.get("version", "?"),
                                len(custom))
                else:
                    log.info("Merged %d custom dimension(s) from Supabase", len(custom))
        except Exception as e:
            log.warning("Could not read stored schema (%s) — local core only", e)
    return schema


def build_schema_string(schema: dict) -> str:
    """Generate the JSON schema string for the extraction prompt."""
    lines = ["{"]
    for dim in schema.get("array_dimensions", []):
        lines.append(f'  "{dim["key"]}": [],')
        lines.append(f'    // {dim["prompt"]}')
        lines.append("")
    for dim in schema.get("text_dimensions", []):
        lines.append(f'  "{dim["key"]}": null,')
        lines.append(f'    // {dim["prompt"]}')
        lines.append("")
    for dim in schema.get("custom_dimensions", []):
        default = "[]" if dim.get("type") == "array" else "null"
        lines.append(f'  "{dim["key"]}": {default},')
        lines.append(f'    // {dim.get("prompt", dim.get("label", dim["key"]))}')
        lines.append("")
    for key, nested in schema.get("nested_dimensions", {}).items():
        fields = {k: "null" for k in nested.get("fields", {})}
        lines.append(f'  "{key}": {json.dumps(fields)},')
        lines.append(f'    // {nested.get("prompt", "")}')
        lines.append("")
    lines.append("}")
    return "\n".join(lines)

# ── Metadata extraction via Claude ────────────────────────────────────────────

def build_extraction_prompt(title: str, author: str, abstract: str, body: str,
                            schema: Optional[dict] = None) -> str:
    schema_str = build_schema_string(schema) if schema else ""
    excerpt    = body[:EXTRACT_TEXT_MAX] if body else ""
    truncated  = "…[truncated]" if len(body) > EXTRACT_TEXT_MAX else ""
    # `author` is deliberately NOT sent: no extracted dimension needs it, and
    # leaving it out keeps author names out of the extraction calls (data
    # minimisation, docs/gdpr-review.md). The parameter stays for API stability.
    return (
        f"Title: {title}\n"
        f"Abstract: {abstract[:800] if abstract else '(none)'}\n"
        f"Content: {excerpt}{truncated}\n\n"
        f"Extract metadata using this JSON structure:\n{schema_str}"
    )


def extract_metadata(anthropic_client, title: str, author: str,
                     abstract: str, body: str,
                     schema: Optional[dict] = None,
                     model: Optional[str] = None) -> Optional[dict]:
    """Call Claude to extract structured metadata. Returns dict or None."""
    system = schema.get("system_prompt", "") if schema else ""
    try:
        resp = anthropic_client.messages.create(
            model=model or EXTRACTION_MODEL,
            max_tokens=2000,
            system=system,
            messages=[{
                "role": "user",
                "content": build_extraction_prompt(title, author, abstract, body, schema),
            }],
        )
        raw = resp.content[0].text.strip()
        if raw.startswith("```"):
            parts = raw.split("```")
            raw = parts[1].lstrip("json").strip() if len(parts) > 1 else raw
        return json.loads(raw)
    except json.JSONDecodeError as e:
        log.warning("  Extraction JSON parse error: %s", e)
        return None
    except Exception as e:
        log.warning("  Extraction failed: %s", e)
        return None


def _clean_array(val) -> list:
    """Return a list, empty list if None or wrong type."""
    if isinstance(val, list):
        return [str(v) for v in val if v]
    return []


# ── Controlled vocabularies ───────────────────────────────────────────────────
# Each array column holds only the values defined in extraction_schema.json
# (spelling variants, and the variants listed under "synonyms", mapped onto them). Anything else the model returns, which
# some prompts invite ("Add others if clearly applicable"), is kept, not lost:
# it goes to custom_metadata.off_vocab[<field>]. Fields without a value list
# (geographic_context) are left as they are.

_VOCAB_CACHE: Optional[dict] = None


def _canon(v) -> str:
    s = str(v).lower().strip()
    s = re.sub(r"\s+and\s+", " & ", s)
    s = re.sub(r"[\s\-_]+", " ", s)
    s = re.sub(r"\s*/\s*", " / ", s)
    return s.strip(" .;:")


def core_vocab() -> dict:
    """{field: {canonical spelling: defined value}} from the local schema."""
    global _VOCAB_CACHE
    if _VOCAB_CACHE is None:
        local = Path(__file__).parent / "extraction_schema.json"
        dims = json.loads(local.read_text()).get("array_dimensions", [])
        _VOCAB_CACHE = {}
        for d in dims:
            if not d.get("values"):
                continue
            m = {_canon(v): v for v in d["values"]}
            # "synonyms": {variant: defined value} — variants mapped on purpose
            for variant, target in (d.get("synonyms") or {}).items():
                if target in d["values"]:
                    m[_canon(variant)] = target
            _VOCAB_CACHE[d["key"]] = m
    return _VOCAB_CACHE


def vocab_split(arrays: dict) -> tuple:
    """Split {field: [values]} into (defined values, off-vocabulary values)."""
    voc = core_vocab()
    clean, off = {}, {}
    for k, vs in arrays.items():
        if k not in voc:
            clean[k] = vs
            continue
        keep, extra = [], []
        for v in vs:
            hit = voc[k].get(_canon(v))
            if hit:
                if hit not in keep:
                    keep.append(hit)
            elif v not in extra:
                extra.append(v)
        clean[k] = keep
        if extra:
            off[k] = extra
    return clean, off


def _clean_str(val) -> Optional[str]:
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _clean_impact_block(val) -> Optional[dict]:
    if not isinstance(val, dict):
        return None
    cleaned = {k: _clean_str(v) for k, v in val.items()}
    return cleaned if any(cleaned.values()) else None

# ── Supabase writes ───────────────────────────────────────────────────────────

STANDARD_ARRAY_KEYS = {"research_approach", "artistic_medium", "methodological_framing",
                       "geographic_context", "impact_types",
                       "impact_evidence_level", "impact_scope_domain",
                       "research_themes", "relevance_reach"}
STANDARD_TEXT_KEYS  = {"research_question", "methods_described", "key_findings",
                       "materials_tools", "theoretical_refs", "debates_addressed"}
STANDARD_NESTED_KEYS = {"impact_potential", "impact_actual"}


def _merged_custom_metadata(sb: Client, expo_id: int, custom: dict) -> dict:
    """custom_metadata is shared: classifier labels (e.g. `sdg_labels`) live in
    it too. Writing only the extracted custom dimensions used to wipe those
    labels, so merge into the stored value instead."""
    try:
        r = sb.table("expositions").select("custom_metadata").eq("id", expo_id).execute()
        current = (r.data[0].get("custom_metadata") or {}) if r.data else {}
    except Exception as e:
        log.warning("  Could not read custom_metadata for %d (%s); not writing custom dims", expo_id, e)
        return None
    return {**current, **custom}


def upsert_exposition(sb: Client, expo: dict, metadata: Optional[dict] = None,
                      schema: Optional[dict] = None):
    row = {
        "id":         expo["id"],
        "title":      expo.get("title", "Untitled"),
        "author":     author_name(expo.get("author")),
        "abstract":   expo.get("abstract") or expo.get("description") or "",
        "keywords":   keywords(expo),
        "created_at": expo.get("created") or expo.get("date") or "",
        "url":        expo_url(expo),
        "indexed_at": datetime.now(timezone.utc).isoformat(),
    }

    row["published_in"] = [
        p.get("name", "") for p in expo.get("published_in", []) if p.get("name")
    ]
    lang_text = expo.get("abstract") or expo.get("description") or expo.get("title") or ""
    row["language"] = detect_language(lang_text)

    if metadata:
        arrays, off_vocab = vocab_split({k: _clean_array(metadata.get(k)) for k in STANDARD_ARRAY_KEYS})
        row.update(arrays)
        for k in STANDARD_TEXT_KEYS:
            row[k] = _clean_str(metadata.get(k))
        for k in STANDARD_NESTED_KEYS:
            row[k] = _clean_impact_block(metadata.get(k))
        row["extracted_at"] = datetime.now(timezone.utc).isoformat()

        # Custom dimensions + off-vocabulary values → custom_metadata JSONB
        custom = {"off_vocab": off_vocab}
        if schema:
            for dim in schema.get("custom_dimensions", []):
                key = dim["key"]
                val = metadata.get(key)
                if val is None:
                    continue
                custom[key] = _clean_array(val) if dim.get("type") == "array" else _clean_str(val)
        merged = _merged_custom_metadata(sb, expo["id"], custom)
        if merged is not None:
            row["custom_metadata"] = merged

    sb.table("expositions").upsert(row).execute()


ABSTRACT_PAGE = -3   # negative page_id namespace for the title+abstract chunk


def upsert_chunks(sb: Client, expo_id: int, page_id: int,
                  chunks: list[str], embeddings: list[list[float]],
                  source: str = "text"):
    sb.table("exposition_chunks") \
      .delete() \
      .eq("exposition_id", expo_id) \
      .eq("page_id", page_id) \
      .execute()

    rows = [
        {"exposition_id": expo_id, "page_id": page_id,
         "chunk_index": i, "text": chunk, "embedding": emb, "source": source}
        for i, (chunk, emb) in enumerate(zip(chunks, embeddings))
    ]
    if rows:
        sb.table("exposition_chunks").insert(rows).execute()


def abstract_chunk_text(title: str, abstract: str) -> str:
    """Title + abstract as one searchable chunk — the cleanest thematic signal,
    and often the only good text for media-heavy / text-sparse expositions."""
    parts = [p.strip() for p in (title, abstract) if p and p.strip()]
    return "\n\n".join(parts)


def upsert_abstract_chunk(openai: OpenAI, sb: Client, expo_id: int,
                          title: str, abstract: str):
    text = abstract_chunk_text(title, abstract)
    if not text:
        return
    emb = embed_all(openai, [text])
    upsert_chunks(sb, expo_id, ABSTRACT_PAGE, [text], emb, source="abstract")


def is_indexed(sb: Client, expo_id: int) -> bool:
    r = sb.table("expositions").select("id").eq("id", expo_id).execute()
    return len(r.data) > 0


def needs_extraction(sb: Client, expo_id: int) -> bool:
    """True if the exposition has no extracted_at timestamp.
    Expositions marked unavailable (404 on RC) are excluded — use --force to retry them."""
    r = sb.table("expositions").select("extracted_at,unavailable").eq("id", expo_id).execute()
    if not r.data:
        return True
    row = r.data[0]
    if row.get("unavailable"):
        return False
    return row.get("extracted_at") is None

# ── Core indexing logic ───────────────────────────────────────────────────────

def index_exposition(openai: OpenAI, sb: Client, expo: dict, anthropic_client=None,
                     schema: Optional[dict] = None):
    expo_id = expo["id"]
    title   = expo.get("title", "Untitled")[:70]
    log.info("  Fetching full JSON for '%s' (%d)", title, expo_id)

    content = fetch_expo_json(expo_id)
    if content is NOT_FOUND:
        upsert_exposition(sb, expo, None, schema)   # row needed so is_indexed() skips it
        mark_unavailable(sb, expo_id)               # …then blanked immediately
        return

    full_title = expo.get("title", "") or ""
    abstract   = expo.get("abstract") or expo.get("description") or ""

    metadata = None
    if anthropic_client and content:
        pages    = extract_pages(content)
        body     = "\n\n".join(p["text"] for p in pages)
        log.info("  Extracting metadata…")
        metadata = extract_metadata(
            anthropic_client, title,
            author_name(expo.get("author")), abstract, body, schema,
        )
        if metadata:
            log.info("  Extraction OK — approach: %s  impact: %s",
                     metadata.get("research_approach", []),
                     metadata.get("impact_types", []))
        time.sleep(CLAUDE_DELAY)

    upsert_exposition(sb, expo, metadata, schema)

    # Title + abstract as a dedicated searchable chunk — independent of body
    # text, so media-heavy / text-sparse expositions are still findable.
    upsert_abstract_chunk(openai, sb, expo_id, full_title, abstract)

    if not content:
        return

    pages = extract_pages(content)
    if not pages:
        log.info("  No text content found")
        return

    total_chunks = 0
    for page in pages:
        chunks = chunk_text(page["text"])
        if not chunks:
            continue
        embeddings = embed_all(openai, chunks)
        upsert_chunks(sb, expo_id, page["page_id"], chunks, embeddings)
        total_chunks += len(chunks)

    log.info("  Stored %d chunk(s) across %d page(s)", total_chunks, len(pages))


def _parse_published_in(pub) -> list:
    """Accept RC API format (list of dicts with 'name') or Supabase format (list of strings)."""
    if not pub:
        return []
    if isinstance(pub[0], dict):
        return [p.get("name", "") for p in pub if p.get("name")]
    return [p for p in pub if isinstance(p, str) and p]


def extract_only_exposition(sb: Client, expo: dict, anthropic_client,
                            schema: Optional[dict] = None):
    """Run extraction on an already-indexed exposition without re-embedding."""
    expo_id = expo["id"]
    title   = expo.get("title", "Untitled")[:70]
    log.info("  Fetching JSON for extraction: '%s' (%d)", title, expo_id)

    content = fetch_expo_json(expo_id)
    if content is NOT_FOUND:
        mark_unavailable(sb, expo_id)
        return
    if not content:
        return

    pages    = extract_pages(content)
    body     = "\n\n".join(p["text"] for p in pages)
    abstract = expo.get("abstract") or expo.get("description") or ""

    metadata = extract_metadata(
        anthropic_client, title,
        author_name(expo.get("author")), abstract, body, schema,
    )
    if not metadata:
        return

    log.info("  Extraction OK — approach: %s  impact: %s",
             metadata.get("research_approach", []),
             metadata.get("impact_types", []))

    # Update only the extracted fields, leave embeddings untouched. Built from
    # the schema key sets so the payload always matches the current schema
    # (never hardcode columns here — that is how impact_scope drifted).
    update = {
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "published_in": _parse_published_in(expo.get("published_in")),
        "language":     detect_language(expo.get("abstract") or expo.get("description") or expo.get("title") or ""),
    }
    arrays, off_vocab = vocab_split({k: _clean_array(metadata.get(k)) for k in STANDARD_ARRAY_KEYS})
    update.update(arrays)
    for k in STANDARD_TEXT_KEYS:
        update[k] = _clean_str(metadata.get(k))
    for k in STANDARD_NESTED_KEYS:
        update[k] = _clean_impact_block(metadata.get(k))
    if off_vocab:
        log.info("  Off-vocabulary values kept aside: %s", off_vocab)

    # Custom dimensions + off-vocabulary values → custom_metadata JSONB
    custom = {"off_vocab": off_vocab}
    if schema:
        for dim in schema.get("custom_dimensions", []):
            key = dim["key"]
            val = metadata.get(key)
            if val is None:
                continue
            custom[key] = _clean_array(val) if dim.get("type") == "array" else _clean_str(val)
    merged = _merged_custom_metadata(sb, expo_id, custom)
    if merged is not None:
        update["custom_metadata"] = merged

    sb.table("expositions").update(update).eq("id", expo_id).execute()
    time.sleep(CLAUDE_DELAY)

# ── Pipeline entry points ─────────────────────────────────────────────────────

def run_language_only(limit: Optional[int] = None):
    """Fast pass: detect and store language for all expositions. No Claude calls."""
    _, sb, _ = get_clients()
    if not LANGDETECT:
        log.error("langdetect not installed — run: pip3 install --break-system-packages langdetect")
        sys.exit(1)
    expositions = fetch_internal_research()
    log.info("Detecting language for %d expositions", len(expositions))
    if limit:
        expositions = expositions[:limit]
    done = failed = 0
    for i, expo in enumerate(expositions, 1):
        expo_id = expo.get("id")
        if not expo_id:
            continue
        text = expo.get("abstract") or expo.get("description") or expo.get("title") or ""
        lang = detect_language(text)
        try:
            sb.table("expositions").update({"language": lang}).eq("id", expo_id).execute()
            done += 1
        except Exception as e:
            log.warning("[%d/%d] Failed %d: %s", i, len(expositions), expo_id, e)
            failed += 1
        if i % 200 == 0:
            log.info("  %d / %d updated", i, len(expositions))
    log.info("Done — updated: %d  failed: %d", done, failed)


def fetch_all_expositions_from_db(sb: Client, fields: str) -> list[dict]:
    """Paginate through all exposition rows in Supabase."""
    PAGE, offset, all_rows = 1000, 0, []
    while True:
        r = sb.table("expositions").select(fields).range(offset, offset + PAGE - 1).execute()
        if not r.data:
            break
        all_rows.extend(r.data)
        if len(r.data) < PAGE:
            break
        offset += PAGE
    return all_rows


def get_nested_path(data, path: str):
    """Follow a dot-separated path into a nested dict/list."""
    if not path:
        return data
    current = data
    for key in path.split("."):
        if isinstance(current, dict):
            current = current.get(key)
        else:
            return None
    return current


def extract_classifier_labels(response_json: dict, clf: dict) -> list[str]:
    """Parse a classifier API response into a flat list of label strings."""
    resp = clf.get("response", {})
    array_path  = resp.get("array_path", "")
    label_field = resp.get("label_field", "")
    score_field = resp.get("score_field", "")
    try:
        threshold = float(resp.get("threshold", 0.5))
    except (TypeError, ValueError):
        threshold = 0.5

    items = get_nested_path(response_json, array_path) if array_path else response_json
    if not isinstance(items, list):
        return []

    labels = []
    for item in items:
        if isinstance(item, str):
            labels.append(item)
        elif isinstance(item, dict):
            # label_field / score_field may be dot-paths into nested objects
            # (e.g. Aurora SDG: label at "sdg.name", score at "prediction").
            if score_field:
                try:
                    score = float(get_nested_path(item, score_field))
                except (TypeError, ValueError):
                    continue
                if score < threshold:
                    continue
            if label_field:
                lbl = get_nested_path(item, label_field)
                if lbl:
                    labels.append(str(lbl))
    return labels


def update_classifier_filter_config(sb: Client, clf: dict, rows: list[dict]):
    """Add or refresh the classifier's filter dimension in pipeline_config.filter_config."""
    storage_key = clf["storage_key"]

    all_labels: set[str] = set()
    for row in rows:
        meta = row.get("custom_metadata") or {}
        for lbl in (meta.get(storage_key) or []):
            if lbl:
                all_labels.add(str(lbl))

    if not all_labels:
        return

    try:
        r = sb.table("pipeline_config").select("value").eq("key", "filter_config").execute()
        filter_config = list(r.data[0]["value"]) if r.data else []
    except Exception:
        filter_config = []

    filter_config = [f for f in filter_config if f.get("key") != storage_key]
    filter_config.append({
        "key":    storage_key,
        "label":  clf["name"],
        "tip":    clf.get("tip", ""),
        "values": sorted(all_labels),
    })

    sb.table("pipeline_config").upsert({
        "key":        "filter_config",
        "value":      filter_config,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }).execute()
    log.info("  filter_config updated — %d distinct labels for '%s'", len(all_labels), clf["name"])


def run_classifiers(force: bool = False, limit: Optional[int] = None):
    """Call all enabled external classifiers and store labels in custom_metadata."""
    _, sb, _ = get_clients()

    try:
        r = sb.table("pipeline_config").select("value").eq("key", "classifier_config").execute()
        configs = r.data[0]["value"] if r.data else []
    except Exception as e:
        log.error("Could not load classifier_config from Supabase: %s", e)
        sys.exit(1)

    enabled = [c for c in (configs or []) if c.get("enabled", True)]
    if not enabled:
        log.info("No enabled classifiers in pipeline_config.classifier_config")
        return

    log.info("Found %d enabled classifier(s)", len(enabled))

    rows = fetch_all_expositions_from_db(sb, "id,title,keywords,abstract,custom_metadata")
    log.info("Loaded %d expositions from Supabase", len(rows))
    if limit:
        rows = rows[:limit]

    for clf in enabled:
        name        = clf["name"]
        storage_key = clf["storage_key"]
        endpoint    = clf["endpoint"]
        method      = clf.get("method", "POST").upper()
        inp         = clf.get("input", {})
        input_field = inp.get("field", "text")
        text_fields = inp.get("text_fields", ["title", "keywords", "abstract"])
        try:
            rate_limit = float(clf.get("rate_limit", 5))
        except (TypeError, ValueError):
            rate_limit = 5.0
        delay = 1.0 / max(rate_limit, 0.1)
        hdrs  = {"Content-Type": "application/json", **clf.get("headers", {})}

        log.info("\nClassifier: %s  [storage_key=%s]", name, storage_key)
        done = skipped = failed = 0

        for i, expo in enumerate(rows, 1):
            meta = dict(expo.get("custom_metadata") or {})
            if not force and meta.get(storage_key) is not None:
                skipped += 1
                continue

            parts = []
            if "title"    in text_fields and expo.get("title"):
                parts.append(expo["title"])
            if "keywords" in text_fields and expo.get("keywords"):
                kw = expo["keywords"]
                parts.append(", ".join(str(k) for k in kw if k) if isinstance(kw, list) else str(kw))
            if "abstract" in text_fields and expo.get("abstract"):
                parts.append(expo["abstract"])

            text = " ".join(parts).strip()
            if not text:
                skipped += 1
                continue

            try:
                if method == "GET":
                    resp = requests.get(endpoint, params={input_field: text},
                                        headers=hdrs, timeout=30)
                else:
                    resp = requests.post(endpoint, json={input_field: text},
                                         headers=hdrs, timeout=30)
                resp.raise_for_status()
                response_json = resp.json()
            except Exception as e:
                log.warning("[%d/%d] API error for expo %d: %s", i, len(rows), expo["id"], e)
                failed += 1
                time.sleep(delay)
                continue

            labels = extract_classifier_labels(response_json, clf)
            meta[storage_key] = labels
            sb.table("expositions").update({"custom_metadata": meta}).eq("id", expo["id"]).execute()
            done += 1

            if done % 100 == 0:
                log.info("  %d classified…", done)

            time.sleep(delay)

        log.info("  %s — done: %d  skipped: %d  failed: %d", name, done, skipped, failed)

        # Reload rows with fresh custom_metadata for filter_config update
        if done > 0 or force:
            fresh = fetch_all_expositions_from_db(sb, "id,custom_metadata")
            update_classifier_filter_config(sb, clf, fresh)


def run_portals_only(limit: Optional[int] = None):
    """Fast pass: update only the published_in column from the RC master list. No Claude calls."""
    _, sb, _ = get_clients()
    expositions = fetch_internal_research()
    log.info("Updating published_in for %d expositions", len(expositions))
    if limit:
        expositions = expositions[:limit]
    done = skipped = 0
    for i, expo in enumerate(expositions, 1):
        expo_id = expo.get("id")
        if not expo_id:
            continue
        portals = [p.get("name", "") for p in expo.get("published_in", []) if p.get("name")]
        try:
            sb.table("expositions").update({"published_in": portals}).eq("id", expo_id).execute()
            done += 1
        except Exception as e:
            log.warning("[%d/%d] Failed %d: %s", i, len(expositions), expo_id, e)
            skipped += 1
        if i % 100 == 0:
            log.info("  %d / %d updated", i, len(expositions))
    log.info("Done — updated: %d  failed: %d", done, skipped)


def run(force: bool = False, extract_only: bool = False, limit: Optional[int] = None,
        peer_reviewed: bool = False, pending_only: bool = False, core_only: bool = False):
    openai, sb, anthropic_client = get_clients()
    schema = load_schema(sb)
    if core_only and schema.get("custom_dimensions"):
        log.info("--core-only: leaving %d custom dimension(s) out of extraction",
                 len(schema["custom_dimensions"]))
        schema["custom_dimensions"] = []
    log.info("Schema loaded — %d array + %d text + %d custom dimensions",
             len(schema.get("array_dimensions", [])),
             len(schema.get("text_dimensions", [])),
             len(schema.get("custom_dimensions", [])))

    if extract_only:
        # Avoid the map.rcdata.org dependency — query Supabase directly for rows
        # that need extraction (no extracted_at, not marked unavailable).
        all_rows = fetch_all_expositions_from_db(
            sb, "id,title,author,abstract,published_in,unavailable,extracted_at,"
                "research_approach,research_themes"
        )
        if force:
            expositions = all_rows
        elif pending_only:
            # Strictly the never-extracted rows (no extracted_at timestamp, not
            # marked unavailable) — i.e. the "pending extraction" count reported
            # by Corpus Analytics. Unlike the resume filter below this does NOT
            # re-touch older-schema rows that already carry an extraction, so it
            # adds only genuinely new expositions to the extracted set.
            expositions = [r for r in all_rows
                           if not r.get("unavailable") and r.get("extracted_at") is None]
        else:
            # "Needs extraction" = never extracted, OR extracted under an older
            # schema that predates the current relevance axis (no research_themes).
            # The latter matters when resuming after a schema upgrade: rows from a
            # prior run carry an extracted_at but lack the new v2.x fields.
            expositions = [r for r in all_rows
                           if not r.get("unavailable") and (
                               r.get("extracted_at") is None or
                               not r.get("research_approach") or
                               not r.get("research_themes")
                           )]
        log.info("Found %d expositions needing extraction (from Supabase)", len(expositions))
    else:
        expositions = fetch_internal_research()
        log.info("Found %d expositions in master list", len(expositions))
        if not (peer_reviewed or limit):
            sweep_withdrawn(sb, {e.get("id") for e in expositions if e.get("id")})

    if peer_reviewed:
        before = len(expositions)
        expositions = [e for e in expositions if is_peer_reviewed(e.get("published_in"))]
        log.info("Peer-reviewed filter: %d → %d expositions", before, len(expositions))

    if limit:
        expositions = expositions[:limit]
        log.info("Processing first %d (--limit)", limit)

    done = skipped = failed = 0

    for i, expo in enumerate(expositions, 1):
        expo_id = expo.get("id")
        if not expo_id:
            continue

        prefix = f"[{i}/{len(expositions)}]"

        if extract_only:
            # List was pre-filtered from Supabase (already indexed, not yet extracted).
            if not anthropic_client:
                log.error("--extract-only requires ANTHROPIC_API_KEY to be set")
                sys.exit(1)
            log.info("%s Extracting %d", prefix, expo_id)
            try:
                extract_only_exposition(sb, expo, anthropic_client, schema)
                done += 1
            except Exception as e:
                log.error("%s Failed %d: %s", prefix, expo_id, e)
                failed += 1
        else:
            if not force and is_indexed(sb, expo_id):
                log.info("%s Already indexed %d — skipping", prefix, expo_id)
                skipped += 1
                continue
            log.info("%s Indexing %d", prefix, expo_id)
            try:
                index_exposition(openai, sb, expo, anthropic_client, schema)
                done += 1
            except Exception as e:
                log.error("%s Failed %d: %s", prefix, expo_id, e)
                failed += 1

        time.sleep(REQUEST_DELAY)

    log.info("Done — processed: %d  skipped: %d  failed: %d", done, skipped, failed)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="RC Indexing Pipeline")
    ap.add_argument("--force", action="store_true",
                    help="Re-index / re-extract even if already processed")
    ap.add_argument("--extract-only", action="store_true",
                    help="Only run metadata extraction (skip embedding); "
                         "targets expositions with no extracted_at timestamp")
    ap.add_argument("--limit", type=int, metavar="N",
                    help="Process only the first N expositions (for testing)")
    ap.add_argument("--portals-only", action="store_true",
                    help="Fast pass: update only published_in from RC API, no Claude calls")
    ap.add_argument("--language-only", action="store_true",
                    help="Fast pass: detect and store language for all expositions, no Claude calls")
    ap.add_argument("--classify-only", action="store_true",
                    help="Run all enabled external classifiers (reads config from Supabase pipeline_config)")
    ap.add_argument("--model", metavar="ID",
                    help="Override the extraction model (e.g. claude-sonnet-4-6, claude-opus-4-8)")
    ap.add_argument("--peer-reviewed", action="store_true",
                    help="Restrict to peer-reviewed journal expositions "
                         "(the 6 venues in PEER_REVIEWED_VENUE_PHRASES; ~877 of the corpus)")
    ap.add_argument("--pending-only", action="store_true",
                    help="With --extract-only: process ONLY never-extracted rows "
                         "(no extracted_at, not unavailable) — the 'pending' count. "
                         "Does not re-extract older-schema rows the resume filter would sweep in.")
    ap.add_argument("--core-only", action="store_true",
                    help="Extract only the core v2.4 schema, leaving out the custom "
                         "dimensions stored by the app's schema builder, so new codings "
                         "stay comparable with the peer-reviewed set")
    args = ap.parse_args()
    if args.model:
        EXTRACTION_MODEL = args.model
        log.info("Extraction model overridden → %s", EXTRACTION_MODEL)
    if args.portals_only:
        run_portals_only(limit=args.limit)
    elif args.language_only:
        run_language_only(limit=args.limit)
    elif args.classify_only:
        run_classifiers(force=args.force, limit=args.limit)
    else:
        run(force=args.force, extract_only=args.extract_only, limit=args.limit,
            peer_reviewed=args.peer_reviewed, pending_only=args.pending_only,
            core_only=args.core_only)
