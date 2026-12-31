# Ask the Geoportal

Visitors can ask questions in the main search box, refine an existing search, or
compare up to five results. The interpretation produces a normal Geoportal search
with removable filters. Share that URL to reproduce the search. The last six
exchanges live in browser memory and disappear on reload or New conversation.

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
its excerpt, or hide the conversation to work with the map and facets.

- Keywords only keeps submissions on ordinary search. Quoted, Boolean,
  identifier and advanced searches stay literal. The separate Ask mode lets a
  visitor send a short topic explicitly.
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
`answer`. Messages allow 1,200 characters. Pass active search parameters as a
query string without a leading question mark, preserving repeated filters.
Import-scoped and nonpublic searches are ineligible.

The JSON response contains `status`, `answer`, `citations`, `suggestions`,
`search_params` as ordered pairs, `search_url`, `dictionary_matches` and `usage`.
Each citation supplies an ID, title, relative resource URL, supporting field
and excerpt. Check cited metadata before drawing conclusions about the data.

| Status | Client behavior |
| --- | --- |
| answered | Show citations and follow-ups alongside the interpreted search. |
| clarify | Keep current results and request the missing detail. |
| empty | Offer a different topic or fewer filters. |
| results | Show results when evidence or summary generation is insufficient. |
| keyword | Navigate directly to the literal search. |

HTTP 403 and 404 indicate missing pilot access or a disabled pilot. HTTP 422
indicates invalid input. On 429 or 503 offer standard search and a manual retry.
Cancellation stops browser updates. Provider work already dispatched can incur cost.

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
