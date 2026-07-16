---
name: Chroma metadata filters
overview: Extend Chroma listing metadata with structured fields (price, bedrooms, listing_type, region, area), build dynamic metadata filters for search including buyer budget with GYD/USD conversion, wire filters through match_listing with optional tool args plus auto-loaded lead context, and require a one-time reindex.
todos:
  - id: index-metadata
    content: Expand _listing_metadata with listing_type, bedrooms, region, area, price_amount, price_currency in vectorstore.py
    status: completed
  - id: search-filters
    content: Add SearchFilters, _build_chroma_filter with budget GYD/USD conversion, fallback search in vectorstore.py
    status: completed
  - id: match-listing-filters
    content: Extend match_listing with filter args and _lead_search_filters merge in tools.py
    status: completed
  - id: docs-prompt
    content: Update match_listing guidance in prompts.py and reindex note in README.md
    status: completed
isProject: false
---

# Chroma Metadata Filters for Listing Search

## Goal

Today [`app/vectorstore.py`](app/vectorstore.py) only indexes `agent_id`, `listing_id`, and `status`. Search is pure semantic similarity. This change adds **structured metadata at index time** and **optional metadata filters at query time** for:

- **Budget** — listing `price_amount` / `price_currency`; filter by buyer `budget_max` (with GYD/USD conversion via [`GYD_PER_USD`](app/config.py))
- **Bedrooms** — integer match
- **Rent vs buy** — `listing_type` (`rent` | `sale`), mapped from lead intent `rent` | `buy`
- **Region / area** — normalized strings; region exact match, area via `$in` for lead areas

SQLite remains source of truth; Chroma metadata is the search index.

```mermaid
flowchart LR
    Index[index_listing] --> Meta["metadata: price, bedrooms, listing_type, region, area"]
    Tool[match_listing] --> Filters[merge tool args + Lead record]
    Filters --> Search[search_listings with filter]
    Search --> Chroma[Chroma similarity_search]
    Chroma --> SQLite[Hydrate Listing rows]
```

---

## 1. Richer index metadata — [`app/vectorstore.py`](app/vectorstore.py)

Expand `_listing_metadata(row)`:

| Field | Source | Chroma type | Null sentinel |
|-------|--------|-------------|---------------|
| `listing_type` | `row.listing_type` | str | `""` |
| `bedrooms` | `row.bedrooms` | int | `-1` (land / unknown) |
| `region` | normalized `row.region` | str | `""` |
| `area` | normalized lowercase `row.area` | str | `""` |
| `price_amount` | `row.price_amount` | float | `-1.0` |
| `price_currency` | `row.price_currency` | str | `""` |

Keep existing: `agent_id`, `listing_id`, `status`.

Add small normalizers: `_norm_region()` (strip, title case for known codes like EBD), `_norm_area()` (lowercase strip).

**Reindex required** after deploy: `python -m app.simulate --reindex` (document in README).

---

## 2. Search filter builder — [`app/vectorstore.py`](app/vectorstore.py)

Add a `SearchFilters` dataclass (or TypedDict) with optional fields:

```python
@dataclass
class SearchFilters:
    listing_type: str = ""      # rent | sale
    bedrooms: int = 0         # 0 = no filter
    region: str = ""
    areas: list[str] = None     # normalized area names
    budget_max: float = 0
    budget_currency: str = ""   # USD | GYD
```

Add `_build_chroma_filter(agent_id, filters)` returning a Chroma `$and` clause:

- Always: `agent_id == agent_id`, `status != "gone"`
- **listing_type**: `{"listing_type": {"$eq": "rent"}}` when set
- **bedrooms**: `{"bedrooms": {"$eq": n}}` when `n > 0`
- **region**: `{"region": {"$eq": norm}}` when set
- **areas**: `{"area": {"$in": [...]}}` when non-empty list
- **budget** (buyer max, per your choice):
  - Convert `budget_max` to USD and GYD using `GYD_PER_USD`
  - `$or` branch: `(price_currency=USD AND price_amount <= budget_usd)` OR `(price_currency=GYD AND price_amount <= budget_gyd)`
  - Skip price filter when `price_amount == -1` listings would be excluded naturally only if they have price; listings without price stay searchable when budget filter applied — use `$or` including listings with `price_amount == -1` OR omit budget clause when too restrictive (see fallback)

**Budget edge case:** listings with no price (`price_amount == -1`) should still appear when buyer asks about a specific property. When budget filter is active, use:

```python
{"$or": [
  {"price_amount": {"$lte": 0}},  # no price on file
  {"$and": [{"price_currency": "USD"}, {"price_amount": {"$lte": budget_usd}}]},
  {"$and": [{"price_currency": "GYD"}, {"price_amount": {"$lte": budget_gyd}}]},
]}
```

Update `search_listings(agent_id, query, k=5, filters: SearchFilters | None = None)`:

1. Build filter from `filters` (or empty)
2. `similarity_search(query, k=k, filter=...)`
3. Hydrate from SQLite (unchanged)
4. Keep `_bedroom_boost` as tie-breaker when bedrooms filter not applied

**Fallback when zero results:** retry search with relaxed filters (drop area → drop budget → drop bedrooms/region/listing_type) so a strict filter never returns empty when semantic matches exist. Return best available tier; optional debug suffix in tool output only if needed (skip for MVP).

---

## 3. Wire filters into `match_listing` — [`app/tools.py`](app/tools.py)

Extend tool signature with optional filter args the LLM can pass:

```python
@tool
def match_listing(
    query: str,
    listing_type: str = "",
    bedrooms: int = 0,
    region: str = "",
    area: str = "",
    budget_max: float = 0,
    budget_currency: str = "",
) -> str:
```

Add `_lead_search_filters(lead_id) -> SearchFilters` that loads [`Lead`](app/db.py) and maps:

| Lead field | Filter |
|------------|--------|
| `intent == "rent"` | `listing_type=rent` |
| `intent == "buy"` | `listing_type=sale` |
| `budget_max` / `budget_currency` | budget filter |
| `areas` JSON | `areas` list |

Merge logic: **explicit tool args override lead defaults** (tool arg wins if non-empty / non-zero).

Call: `search_listings(current_agent_id.get(), query, k=3, filters=merged)`.

Update tool docstring so the model knows to pass `listing_type`, `bedrooms`, `region`, `area`, `budget_max`, `budget_currency` when the buyer stated them.

---

## 4. Prompt nudge — [`app/prompts.py`](app/prompts.py)

Under TOOLS / `match_listing` bullet, add:

- Pass `listing_type` (`rent`/`sale`), `bedrooms`, `region`, `area`, and `budget_max` + `budget_currency` when known from the conversation
- Filters narrow inventory; still pass a descriptive `query` for semantic match

No change to agent graph structure.

---

## 5. Docs — [`README.md`](README.md)

- Note enriched Chroma metadata and filter behavior
- **Must run** `python -m app.simulate --reindex` after upgrade
- Brief note: area filter is exact on normalized area name; fuzzy area matching still comes from the embedding query

---

## 6. Verification

Manual checks (no new test files):

1. `python -m app.simulate --reindex`
2. In simulate/Streamlit: `update_lead(intent=rent, budget_max=300000, budget_currency=GYD, areas=Lamaha Gardens)` then query — only rent listings in budget should rank
3. `match_listing(query="house", bedrooms=3, region=EBD)` — metadata filter applied
4. Confirm `gone` listings still excluded
5. Confirm fallback: impossible budget still returns semantic matches after relax

---

## Files changed

| File | Change |
|------|--------|
| [`app/vectorstore.py`](app/vectorstore.py) | Metadata fields, `SearchFilters`, `_build_chroma_filter`, budget conversion, fallback search |
| [`app/tools.py`](app/tools.py) | Extended `match_listing`, `_lead_search_filters` |
| [`app/prompts.py`](app/prompts.py) | Tool usage guidance for filter params |
| [`README.md`](README.md) | Reindex + filter behavior |

No DB schema migration — uses existing `Listing` and `Lead` columns.

---

## Out of scope

- Listing status sync on `under_offer` / `gone` updates (still future)
- Property_type metadata filter
- Changing Chroma collection name (reindex over existing collection is sufficient)
