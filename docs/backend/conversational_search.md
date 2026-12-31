# Ask the Geoportal

Open `/ask` to start a chat. Questions in the main search box also open this
view. The message composer stays on screen while you scroll through the thread.
Swipe through preview images on a phone, or open a numbered citation to inspect
the record. Select **Results** to edit filters or switch to the map. Use **Back
to chat** to return with the updated filters and your draft. The plus button
beside the composer lets you choose up to five results for comparison.

For “Lake Superior maps before 1960”, chat searches the feature name in the
catalog and applies Maps and an end year of 1959. An explicit spatial request
can still require choosing between places with the same name.

Share the catalog results URL to reproduce the search. The thread and draft
live in browser memory and disappear on reload or **New conversation**. Each
new request sends at most six recent exchanges, without preview image bytes.

## Local development

The pilot defaults to off. With the normal local PostgreSQL, Elasticsearch and
Redis services available, run these commands from the repository root.

```sh
docker compose up -d api frontend
docker compose exec api bash -lc 'cd /app/backend && python -m db.migrations.create_conversation_spend'
```

The idempotent migration adds a daily spending counter. It does not store patron
identities, questions or answers. Existing keyword search works without it.

For a local pilot, enable `CONVERSATION_ENABLED=true` for the API and frontend
with the same server-only `CONVERSATION_PILOT_TOKEN`. The backend uses its
existing `OPENAI_API_KEY`. Keep these values out of browser configuration and
source control. Recreate both local services after changing their environment.
The existing server-side Geoportal API key keeps search and thumbnail traffic
from sharing the anonymous request allowance. Remote browsers require a signed
pilot session. Deployment and access configuration belong in restricted operations
documentation.

In Auto mode, try “Show me streetcar maps of Minneapolis, Minnesota before 1940.”
Then ask “Only public maps.” Open a numbered source to check the record, expand
its excerpt, or open **Results** to work with the map and facets.

- Keywords only keeps submissions on ordinary search. Quoted, Boolean,
  identifier and advanced searches stay literal in the catalog search box.
  The dedicated chat accepts short topics and quoted follow-up questions.
- Only submissions initiate paid work. New questions go through a same-origin
  POST. Opening a link, editing filters and paging results do not replay turns.
- OpenAI receives the question, recent context and a limited set of public
  metadata fields. The place resolver uses Nominatim. Omit sensitive information.
  The application sets `store: false`. See [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data/).
- A visitor can make five turns per minute. A shared UTC daily ledger reserves a
  conservative maximum before each provider call and reconciles reported tokens
  at standard rates. Unknown outcomes keep their reservations. The default
  `CONVERSATION_DAILY_USD` is 5. The allowance covers this feature and the field
  experiment. Other OpenAI workloads have independent billing. Review the
  provider price constants before changing models.

## API

Pilot clients send `POST /api/v1/search/conversation` with the server-only
`X-Conversation-Token` header. The React Router route `POST /search/conversation`
supplies this header and forwards institutional constraints and challenge context.
A request body can be as small as the following.

```json
{
  "message": "Show me streetcar maps of Minneapolis, Minnesota",
  "mode": "auto",
  "search_params": "include_filters[year_range][end]=1939",
  "history": [],
  "selected_ids": []
}
```

Use `auto`, `ask` or `keyword` mode. Each history entry contains `question` and
`answer`. Pass back the optional `visual_query` from the reply to retain visual
intent across filter refinements. Include `visual_ids` in display order (up to
three IDs from `visual_matches`) for questions about the previews. The API
rechecks visibility, filters and thumbnail contents before discussing those
maps. For questions about cited records, send `citation_ids` (up to five IDs
in citation order). The API checks these against the active catalog search.
The browser never needs to send images back.
Messages allow 1,200 characters. Pass active search parameters as a
query string without a leading question mark, preserving repeated filters.
Import-scoped and nonpublic searches are ineligible.

Each discovery reply includes `total_count` from the catalog query that produced
its results. This counts matching catalog records across all pages. Chat uses
up to eight records for evidence and typically highlights up to three. Visual
matches come from a separate index. Clarifications, comparisons and discussions
of previous records have no new catalog total and return `null`.

The JSON response contains `status`, `answer`, `citations`, `suggestions`,
`search_params` as ordered pairs, `search_url`, `search_note`, `visual_matches`,
`visual_answer`, `dictionary_matches` and `usage`. The optional visual
recommendation refers to the first returned preview and its AI description.
Each citation supplies an ID, title, relative resource URL, supporting field
and excerpt. A citation can also include a `preview` JPEG data URL for a
published, public record with a usable local thumbnail. These previews work
without the visual index. The model receives only the IDs of records that have
thumbnails, alongside the usual metadata. The browser displays each image
beside its citation and leaves the image out of conversation history.
Check cited metadata before drawing conclusions about the data.

| Status | Client behavior |
| --- | --- |
| answered | Show citations and follow-ups alongside the interpreted search. |
| guidance | Keep current results and show the reviewed links in `external_sources`. |
| clarify | Keep current results and request the missing detail. |
| empty | Offer a different topic or fewer filters. |
| results | Show results when evidence or summary generation is insufficient. |
| keyword | Navigate directly to the literal search. |

When someone asks where else to search, chat offers a short list of reviewed
destinations. The initial list includes USDA agricultural sources, an Iowa
county table on hogs and pigs, and Data.gov. The service does not browse the web
or send the patron's question to these sites. Explicit outside-source requests
can skip model calls entirely.

HTTP 403 and 404 indicate missing pilot access or a disabled pilot. HTTP 422
indicates invalid input. On 429 or 503 offer standard search and a manual retry.
Cancellation stops browser updates. Provider work already dispatched can incur cost.

For a named U.S. state, the default search uses the catalog Place facet.
This can miss records without a state tag. Explicit intersection or containment
requests still use geometry. A request for maps or datasets uses the catalog's
`include_filter_operator=or` for alternatives within a field. Other fields,
including date and place, still restrict the search.

A focused request can return zero direct matches and useful leads. For example,
“Iowa pork industry maps” searches for pork, hogs, swine or pigs. If no records
match, a separate livestock search keeps the same place, dates and resource
types. The original query and `total_count` stay intact. When broader leads are
shown, `related_topic`, `related_url` and `related_count` describe the separate
search that supplied the citations. Include `related_topic` in the corresponding
history entry so subsequent comparisons can recheck the cited records.
A missing catalog term does not rule out information inside an asset.

When an exploratory request returns no records, the API can try up to three
related keyword searches. It keeps existing filters and theme constraints. A
successful retry changes the editable keywords and explains the change in
`search_note`. The spelling widget stays hidden for interpreted queries.

## Visual discovery pilot

Visual search compares natural language to the actual pixels of cached public
map thumbnails. A separate optional sample has AI-generated descriptions.
Both are experimental discovery aids. The application keeps catalog claims
and their citations separate from visual suggestions. Style, creator and date
attributions still need independent verification.

### Build an image index locally

From `backend/`, install the optional dependencies with `uv sync --extra visual`.
Set `CONVERSATION_VISUAL_DIR` to a private, writable directory outside the
repository. Obtain the following files from the
[pinned CLIP model revision](https://huggingface.co/Xenova/clip-vit-base-patch32/tree/6b7c523703ae26e39be4b03774966f8571c7f523)
and keep these relative paths in that directory.

- `tokenizer.json`
- `onnx/vision_model_quantized.onnx`
- `onnx/text_model_quantized.onnx`

The loader checks file digests before use. The following commands preview the
candidate count and then process up to 500 new or changed previews on CPU.

```sh
python -m scripts.conversation_visual
python -m scripts.conversation_visual --limit 500 --apply
```

The local SQLite index holds 512-dimensional image vectors, resource IDs,
link versions and image digests. Indexing reads locally stored JPEG and PNG
thumbnails from public, published, unsuppressed Maps with successful previews.
It skips missing images, very small images and low-information placeholders.
It does not fetch provider URLs, index every page of an atlas, or modify
catalog metadata. Repeating the job rechecks eligibility and skips indexed
links that have not changed. Rebuild the local index if the underlying cache
changes in place without updating link timestamps.

Set `CONVERSATION_VISUAL_ENABLED=true` and use the same directory and Python
environment for the local API. Requests for visual properties use the local
text encoder. Query-time checks apply the current catalog filters and verify
publication, the preview link and image bytes. Images appear under **Similar
map images** with their own record links. They do not change facets or totals.

### Add a small sample of descriptions

The optional caption job sends public thumbnails to OpenAI. It re-encodes
each image to remove embedded file metadata. Run the dry run before applying
the sample. The existing daily budget covers both captions and embeddings.

```sh
python -m scripts.conversation_visual --caption --limit 20
python -m scripts.conversation_visual --caption --limit 20 --apply
```

Use repeated `--resource-id` arguments to choose the sample. With no IDs the
job samples title groups covering map genres, cities and subjects. Each run
accepts up to 64 previews. Captions are keyed by content digest and model
version. Inspect the results for mistaken readings, especially on small text.

The visual search embeds the question for comparison with caption vectors
when those are available. It interleaves image and caption candidates and
asks the answer model to choose up to three plausible records using titles,
dates and available descriptions. The answer model receives no image bytes
during a chat. The API returns the verified thumbnail as a JPEG data URL,
along with a separate AI description when available. The visual index is
optional. A missing model or unavailable index leaves catalog search usable.

For evaluation, include visual questions with no literal catalog hits, a
distinct geographic filter, dates, ordinary keywords and negative controls.
Review the actual scans for viewpoint, subject, color and style independently.
Include maps outside the caption sample to detect sampling bias.

## Dictionary experiment and evaluation

Enable `CONVERSATION_DICTIONARY_ENABLED=true` only for the separate experiment.
From the backend directory, preview the work before opting into paid calls.

```sh
python -m scripts.conversation_dictionary
python -m scripts.conversation_dictionary --apply
python -m scripts.evaluate_conversation
python -m scripts.evaluate_conversation --dictionary
python -m scripts.evaluate_conversation --live
```

The first command is a dry run. Applying it syncs up to 10,000 defined fields
from public datasets to a separate Elasticsearch index. Rerun after catalog
changes or an interrupted batch. Content fingerprints skip unchanged entries,
and stale definitions drop out of eligibility before the next sync. Query-time
filters restrict parent IDs before vector and lexical retrieval. Results group
by parent and include the original field definition. Three experimental
suggestions can appear separately from the resource list, totals, facets and map.

The evaluation command without options checks free routing. The two flags
use paid model calls. The versioned fixture has 15 literal queries, 20
interpretation cases and 15 dictionary queries. Dictionary metrics use definition
phrases as provisional relevance labels. Compare Recall@50 and nDCG@10 across
lexical, expanded and reciprocal-rank-fused results. Review the printed claims
against their sources with catalog staff before expanding access. A valid
resource ID alone does not establish that a generated statement is correct.

For offline tests run `python -m pytest tests/services/test_conversation.py`.
The optional concurrent accounting test requires an isolated empty PostgreSQL
database specified by `CONVERSATION_TEST_DATABASE_URL`. From the frontend run
`npm test -- --run` and `npx playwright test -c playwright.conversation.config.ts`.
The browser tests mock model responses and run an axe audit at two viewport sizes.
