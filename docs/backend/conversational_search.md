# Ask the Geoportal

With the optional frontend installed and enabled, open `/ask` or submit a question from the search box. Keyword mode,
quoted text, identifiers and advanced searches stay in the ordinary catalog.
Choose any result title to open its catalog record.

## How discovery works

1. The planner reads the question, current search and up to six recent
   exchanges. It receives a flag when a map filter is active. The map
   coordinates stay with the catalog query.
2. For each of up to three needs, the server joins the primary term and
   the first area name with a space. It sends each query to ordinary catalog
   search with a limit of ten. The place's parent can help explain coverage.
   Only the area name goes into the search text. The server replaces commas
   with spaces and removes standalone Boolean operators from area names.
3. Each query replaces `q` and preserves the patron's active filters,
   including repeated facets, exclusions, year bounds and map geometry.
   The server also applies the current theme's restrictions. Planner
   suggestions about format, resource class, access or dates cannot change
   these filters.
4. The server takes the first hit from each list in plan order, then the
   second from each, and so on. The first occurrence of each ID wins.
   It rechecks the IDs against the public index and active filters, then
   reads published, unsuppressed, undeleted catalog records. Up to ten
   records with titles appear in that order. Coverage and date notes flag
   uncertainty without changing the ranking.
5. The page announces how many records are available. Titles, links and
   coverage notes come from the catalog and server checks. The planner
   supplies search terms and places. Its free-text notes stay out of the
   response.

Use **Search terms and filters** to inspect each query, its hit count
and its link to edit filters. Each count belongs to one query. **Results**
opens the first query in the catalog, where you can change filters or draw
a map area. Choose **Back to chat** to continue with that scope. Set firm
limits in the catalog controls. A date follow-up keeps the search terms
and updates each record's date note using the requested publication or
observation period.

Use the plus button to view up to five records together. Follow-ups
can refer to positions in an earlier list. The server rechecks access and
the current filters before showing those records.

## Requests and responses

The frontend posts to `/search/conversation` through its same-origin server
route. It sends `message`, `mode`, URL-encoded `search_params`, optional
`selected_ids`, `history` and the previous `research` state. History contains only the
patron’s questions and the IDs shown for each turn. The browser keeps the draft
and up to 30 exchanges in tab session storage when available.
**New conversation** clears the draft and thread.

For `text/event-stream`, the server sends `progress` and then one `records`
or `error` event. The `records` event contains the same JSON as a direct
request. It includes `status`, `search_url`, `search_params`, `usage` and
the next `research` state. The `discovery` object contains `records` and
`attempts`. A successful search has status `results`. If the patron requests
a limit that is missing from the active filters, the page shows the following
`message` and announces it with the record count.

> To limit results by date, type, format or access, use Edit filters.

Otherwise `message` is null. For type, format and access, the current
message must explicitly limit results to the proposed value. A passing
mention or a planner preference alone does not trigger the notice.

When there are no matches, `empty` includes an empty record list and a
fixed message. A failed search or exhausted budget returns a fixed error
message. For direct requests these errors use HTTP 503 and 429 respectively.
The page offers **Retry** and **Search as keywords**. **Stop search**
cancels the stream.

## Evaluation

The design was evaluated on 50 written questions with model grading.
This comparison informed the choice to return interleaved catalog records.
It does not measure how well patrons complete real research tasks.

## Local development

The pilot is disabled by default. The API and frontend read
`CONVERSATION_ENABLED` and share a server-only `CONVERSATION_PILOT_TOKEN`.
The frontend supports a server-side `CONVERSATION_INVITE_CODE`. Keep all
credentials out of browser configuration and source control.

The API uses PostgreSQL, Elasticsearch, Redis and the existing
`OPENAI_API_KEY`. From `backend/`, `python -m db.migrations.create_conversation_spend`
creates the daily spending counter in a local development database.
`CONVERSATION_DAILY_USD` defaults to 5. Each turn reserves at most one planner
call, based on its input bound and maximum output tokens. Usage is
reconciled after the call. Uncertain costs stay reserved. Keyword searches
and requests for selected IDs use no model budget.

## Model-free checks

From `backend/` with the local test database available, run

```sh
python -m pytest tests/services/test_conversation.py tests/services/test_conversation_simple.py \
  tests/services/test_research.py tests/services/test_research_planning.py
```

The concurrency test creates and drops its own spending table. Set
`CONVERSATION_TEST_DATABASE_URL` only to a disposable PostgreSQL database.
