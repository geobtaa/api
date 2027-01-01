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

Ordinary catalog URLs are shareable. Research shortlists expire and are scoped to
the pilot visitor. Chat keeps the draft, up to 30 turns and the outside-source
choice in tab session storage. Reloading restores them when storage is available.
**New conversation** clears the draft and thread and keeps the privacy choice. Each
new request sends at most six recent exchanges, without preview image bytes.

## Local development

The pilot defaults to off. With the normal local PostgreSQL, Elasticsearch and
Redis services available, run these commands from the repository root.

```sh
docker compose up -d api frontend
docker compose exec api bash -lc 'cd /app/backend && python -m db.migrations.create_conversation_spend'
```

The idempotent migration adds daily and offline spending counters. It does not store patron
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
  metadata fields, including any matching evidence passages. The place resolver uses Nominatim. Omit sensitive information.
  The application sets `store: false`. See [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data/).
- A visitor can make five turns per minute. A shared UTC daily ledger reserves a
  conservative maximum before each provider call and reconciles reported tokens
  at standard rates. Unknown outcomes keep their reservations. The default
  `CONVERSATION_DAILY_USD` is 5. The allowance covers interactive turns and query embeddings.
  Offline enrichment uses its own limit, described below. Other OpenAI workloads have independent billing. Review the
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
up to eight records for evidence (twelve with hybrid review) and typically
highlights up to three. Visual matches come from a separate index. Clarifications, comparisons and discussions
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
county table on hogs and pigs, and Data.gov. With external lookups disabled, these are static referrals. Explicit outside-source requests
can skip model calls entirely.

HTTP 403 and 404 indicate missing pilot access or a disabled pilot. HTTP 422
indicates invalid input. On 429 or 503 offer standard search and a manual retry.
Cancellation stops browser updates. Provider work already dispatched can incur cost.

For same-name settlements, chat first checks the current region. With no
geographic constraint, it can select a city if its Nominatim importance is
at least 0.65 and exceeds the next exact name by at least 0.15. This lets
the streetcar starter use Minneapolis, Minnesota and show the chosen area
in the editable filters. Close calls still prompt for a place. A qualified
request such as Minneapolis, Kansas goes directly to place lookup.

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

With the original pilot enabled and research mode off, when an exploratory request returns no records, the API can try up to three
related keyword searches. It keeps existing filters and theme constraints. A
successful retry changes the editable keywords and explains the change in
`search_note`. The spelling widget stays hidden for interpreted queries.

## Research mode

Enable `CONVERSATION_RESEARCH_ENABLED=true` on the local API for the second
retriever. Keep the original conversation switch on. Turn off research mode
to revert to catalog search with the original optional experiments. Disabling
conversation also disables access to existing shortlists.

The request accepts the previous response's `research` object and
`allow_external` (false when absent). Current URL filters override prior state.
Chat requests `Accept: text/event-stream`. The API emits `progress`, preliminary
`local` titles and their keyword count on discovery, optional `checking`, then
`final` or `error`. Non-streaming requests get a single JSON reply.
Stopping a stream cancels pending server work. Uncertain paid calls retain
their original reservation. An interactive turn permits up to six general
provider calls and up to eight isolated record reviews (twelve in hybrid mode).
All calls reserve against the same daily interactive dollar limit. Independent reviews increase
the possible cost per turn. At most three reviews run concurrently within a
turn. Hybrid reviews have a 15-second deadline after leaving the queue. Spending limit errors
stop the review and cancel outstanding checks.

Before sending a record for review the server checks each need for a
deterministic outcome. Explicit publication bounds use `dct_issued_s`.
Observation bounds use `dct_temporal_sm`. Only clear years, ranges and ISO
dates outside the requested interval establish a conflict. The service
never substitutes an index year or a publication date for an observation.
It defers ambiguous dates, attribute years and event dates to the reviewer.

An unqualified original term copied from a public record title can establish
a partial input when the title and spatial metadata also confirm the named
area. Additional constraints, regional warnings, negative language and
uncertain scope defer to review. Title evidence cannot establish a direct
answer. Locally resolved assessments include the `fact` code
`date_conflict` or `title_input`. Only unresolved needs are sent for review.
A model failure on another need leaves the local assessment intact.

At most two spare general calls can recheck individual records. The service
reserves room for the final answer and, for multiple needs, comparison. It
retries only missing, duplicate or malformed decisions. A subject mismatch,
a disagreement between related needs or a valid rejection does not trigger
another paid call. Only the affected needs go back for a second assessment.
The same passage and contribution checks apply. A
failed or invalid second check preserves the original verdict. Each attempt
has a five-second timeout and records its initial reason in `rechecked_from`.
The usual per-turn and shared spending limits still apply.

Elasticsearch supplies catalog candidates with date and geographic constraints.
The evidence index contributes lexical and MiniLM nearest-neighbor results.
Optional CLIP and dictionary rankings join by parent ID through reciprocal rank
fusion. Recheck public status, scope and source revision before use. Research
probes fetch up to 60 catalog hits and check up to 90 combined parent IDs.
For each need, up to 60 candidates reach the local semantic reranker after
lexical scoring. The combined shortlist has 30 slots and the reviewer has
eight. Quotes must occur
in the cited field. A title and date can be shown directly if no summary
survives. OCR is a tentative reading and visual similarity is a lead.
Matching terms and valid quotes alone cannot establish every generated claim.

`catalog_total` is the keyword count. `inspected_count` counts reviewed
candidates and `supported_count` counts unique records judged to support a
target in the sample. `total_count` is the count for the linked search.
When evidence adds parents outside the keyword results, `research_set`
identifies a 30-minute shortlist. Redis stores IDs under a random visitor-
and query-scoped key. Results, facets and H3 reapply filters to those IDs.
The normal catalog sort controls display order. Returning to keyword results
removes the shortlist. An expired or mismatched link returns HTTP 410.
Partial retrieval is reported in `unavailable`.

### Planning research projects

With research mode enabled, the planner describes up to three source needs and
up to three geographic areas independently. The service checks their combinations
with a concurrency limit of three. Each need has a description, a catalog term,
up to two alternate terms and an optional date window. A multi-area comparison
can generate up to nine searches before retries. A comparison that also specifies
an explicit spatial relation across multiple geometries requires clarification.

The service treats a publication period as an index filter. An observation
period starts with a dated search and also checks for series cataloged outside
that period. This second search still applies the active user date filters. An
event date or a threshold on a data field stays in the evidence request. These
are model classifications. One time role applies to a turn, so requests mixing
roles need extra review. The independent reviewer checks the target descriptions
against the records. A record spanning two decades can still lack observations
for one of them.

Each search starts with scoped retrieval over catalog records and the enabled
evidence indexes. The service can challenge an inferred facet and try up to
two distinct alternate subjects. For a multiword term it tries a shorter
alternative even if the initial search already has eight direct matches.
Otherwise it retries only while there are fewer than eight unique direct
matches across that need's probes. A second structured call receives counts and up to two public metadata
samples per attempt. It can stop or choose one additional action per target.
The available actions search by subject, series, place plus text or broader
index-year coverage. The server constructs the actual queries, drops duplicates,
retains the theme and limits the combined list to 30 records with eight sent for
review by default. A failed refinement leaves the initial evidence available and marks
the missed stage in `unavailable`. A budget rejection still stops the turn.

The original study area is checked before reducing each candidate pool.
While matches are sparse, a feature or region can be searched by name alone.
For settlements and districts the service can add the place name to the
original term. Both paths retain the user's geographic and facet filters. The explicit
spatial relation path continues to use the requested geometry. Within each
target, retrieval rank, title and metadata terms, dates and an optional local
encoder score determine order. Within each coverage level, records with
repeated normalized titles, dates, formats and resource classes rank after
distinct editions. The service interleaves the target lists so a
large result set for one component cannot consume the entire review budget.
When the shortlist exceeds eight candidates, a final local pass considers the
first twelve. It favors material terms appearing together in one title, subject
heading, description passage, field or document. Candidate rank breaks close
ties, and repeated editions receive a penalty. Each need and area picks in
turn within its eligible candidates. This changes review order without adding
records to the shortlist. With nine distinct components and eight slots one
may still go unreviewed.

Only the first search can invoke the optional paid dictionary experiment.
An explicit correction can drop words from a follow-up. A comparison can refer
back through the six exchanges supplied by the client. The API checks access
and search eligibility again before reading evidence.

The client carries `goal`, `needs`, `areas`, `time_role` and unresolved place choices in `research`
alongside the current topic and references. The tab keeps this state with the
conversation. It is a planning hint, never authorization. An explicit topic
change starts a new plan. New URL filters override prior state. A follow-up
request for methods or details can reopen the cited sources. An unresolved
location can produce another clarification. Discovery without a query, visual
request or meaningful filters must not search the entire catalog.

Each structured area has a name, a parent and a kind. The service can use
state tags directly, search named features as text or resolve a town with
its parent. A nonmatching parent cannot silently select a similarly named
town. A model proposal alone cannot impose containment. The question must
also supply explicit spatial language. For ordinary local discovery the
resolver uses intersection and checks candidate metadata. The reply can
carry multiple names even when no single map rectangle represents all of
them. A saved shortlist preserves the union for the Results link.

The resolver considers administrative level and a parent region inferred
from a distinctive feature or event. Only a unique match among gazetteer
candidates can resolve that hint. The resolver ignores hints when an active
area or explicit spatial relation takes precedence. Inferences can be wrong.
Check the selected geography and edit the filter in Results.

For named localities the API checks titles and spatial labels in addition to
bounding boxes. State-level leads require a local coverage check. This heuristic
can miss relevant records with sparse descriptions or abbreviated place names.
Aerial photos and building footprints require evidence of the requested type.
### Structured evidence experiment

With research mode enabled, set `CONVERSATION_STRUCTURED_EVIDENCE=true` to
try extraction and deterministic selection instead of the per-need model
review below. The switch is off by default. The two paths use the same
rankings, public eligibility checks and eight-record review limit.

The extractor receives a single record's numbered catalog passages. It does
not receive a question, target, history, prior decision or relevance grade.
Inspection can still select passages and dictionary entries using the current
question. Source fields are sorted before numbering. Only public-access
records contribute field definitions and documents. OCR, generated image
descriptions and geographic warnings are excluded from the model input.
Extraction uses the existing provider and its spending reservations.

The service validates proposed types and exact spans in their own passages.
It combines the surviving values with the catalog's structured fields.
`assessments[].evidence` lists kind, value, field, excerpt and origin
(catalog or extraction). **Catalog evidence** displays the quotations in
the chat. A quoted value may still be mislabeled or incidental. The server
retains the original temporal label separately from model-extracted dates.

Redis can reuse verified extractions for 24 hours. Keys incorporate the
model, prompt, schema, record ID and selected passage content. Cache hits
are checked against the current passages. A changed packet causes a miss.
Cache failures allow a fresh extraction under the same spending limit.
The cache stores neither questions nor fit decisions.

Local comparison uses original subject terms and single-passage overlap.
When the pinned local encoder is configured, similarity can corroborate
a paraphrase for partial support. Scores alone cannot establish direct
support. Explicit role-specific dates, geographic coverage, access, material
and measurement constraints affect the decision. Regional leads remain
partial. Multi-source compatibility remains unverified until checked.
Planning and answer generation still use the provider.

### Hybrid evidence experiment

Enable `CONVERSATION_HYBRID_EVIDENCE=true` alongside research mode to try
the hybrid reviewer. This opt-in switch takes precedence over structured
selection. The first eight review slots keep their original ranking. The hybrid
path tries at most one unused alternate subject per need and area under the same
scope rules as the existing subject retries. It reserves up to four extra slots
for distinct editions with a direct match or topical passage evidence. It skips
uncertain geographic coverage in these slots and prioritizes needs with fewer
candidates already under review. An unavailable extra probe leaves the original
pool intact. The combined shortlist remains capped at 30 and all reviews share
the existing dollar limit. This can increase per-turn latency and cost.

1. A separate planning call extracts indispensable phrases, explicitly
   permitted alternatives, geometry and required attributes before seeing
   records. The server checks phrases against the question and target.
   Dates, time roles, area and filters come from the frozen search plan.
   Missing or duplicate entries fall back to the original target. The
   structured hints appear under **How I searched**.
2. Each record uses the structured experiment's content-keyed cache.
   Only facts validated against the current packet reach the reviewer.
   If the packet is new or Redis is unavailable, the reviewer receives
   the native numbered metadata passages without extracted tags. No
   extra live extraction call is made on a miss.
3. A clear date or state conflict excludes that target locally. Missing
   coverage, unverified time bounds, restricted access or a required
   geometry or field that could not be confirmed limit an otherwise
   acceptable record to partial. Only remaining targets go to the
   record-level model. It evaluates contribution and suitability in the
   original research context. Input can satisfy a need directly. A component
   can be at most partial. Context, unauthorized proxies and missing evidence
   are excluded even if accompanied by a plausible use. Source IDs are
   assigned by the server.
4. Each accepted decision needs a specific phrase copied from an eligible
   passage and a plain-text explanation of its use. The server validates
   the span and format. Eligible passage numbers are provided explicitly.
   Within the cited passage, case and spacing can be corrected from the
   original text. A misplaced citation can be rebound to a unique eligible
   passage with the exact wording in the same packet. Repairs use the source
   text, preserve existing limitations and carry the wording repair flag.
   The server cannot prove the proposed use is sound.
   Invalid contributions count as unchecked under `invalid_passage`.
   At most two spare general calls can revisit malformed outcomes while
   reserving one call for the answer. If that reserve prevents requirement
   extraction, the original target is used. All calls respect the shared
   budget. Compatibility remains unverified for multi-source results.

### Experimental component reviewer

Set `CONVERSATION_COMPONENT_REVIEW=true` with hybrid research enabled to
try a single finding per record and source need. The default hybrid reviewer
remains available with the switch off. Both use the same expanded retrieval,
passage validation, call ceiling and spending limits.

The server assigns the original research need. The reviewer identifies a
requested input, a usable component, or a reason to exclude the record.
A component must support a concrete research step without assuming undocumented
properties. If the only use depends on an unverified feature, the reviewer
can reject it with reason `assumption`. A component remains a partial lead.
The server computes fit from the finding, the limitation and the scope checks.

For a recommendation, one title, subject, verified variable or attribute
must also contain the substantive words of the original term or an explicitly
accepted alternative. This check ignores place and generic context words.
It can use the same passage as the reviewer. It never upgrades a result.
A possible synonym without matching catalog terminology stays a lead.
Missing cached facts can affect this distinction.

### Experimental research step checks

Set `CONVERSATION_STEP_REVIEW=true` with hybrid evidence to reconsider
excluded public inputs for individual source needs. It works with either
record reviewer. Both experimental switches default to off.

When two general calls remain in addition to the answer, a methods pass
checks whether a researcher could complete an operation using the record.
It receives numbered record and target pairs. The server checks that a
proposed material phrase occurs in the cited public passage of that record.
It checks the full passage for negative wording before shortening it for
review. A separate verification pass evaluates the proposed operation
against the original need, exclusion reason and documented contents.
Neither pass sees benchmark labels. Verification uses the same model, so
the two assessments can share errors.

Only uniquely confirmed inputs become partial leads for the specific need.
Existing positive decisions, unreviewed records, hard conflicts and records
with uncertain coverage notes stay unchanged. The assessment keeps the
original reason in `rechecked_from` and marks `repair` as `component`.
A missing or malformed confirmation leaves the exclusion in place.
Both passes share the existing budget and request limits. A busy live turn
can skip them even when a reviewer-only benchmark has room.

### Geographic and temporal checks

Set `CONVERSATION_SCOPE_REVIEW=true` with hybrid evidence to check
accepted inputs after the record and optional step reviews. This experiment
defaults to off. It works independently with either record reviewer.
It cannot promote a lead or recover an excluded record.

For an initial observation or publication filter, a documented date conflict
requires every parseable period in the corresponding catalog field to miss
the requested window. If any period is ambiguous the local check abstains.
Separated years are distinct observations. Index years cannot establish a
match. For otherwise unbounded comparison steps with matching subjects,
places and date roles, the check recognizes a single year assigned to another
snapshot. For nearby publication years with a single documented content year,
both years must favor the same competing snapshot. A tie, series or possible
reissue is left for review.

The model receives public catalog passages for one need at a time, including
the study question for context. A geographic exclusion requires a disjoint
finding citing spatial metadata with a distinct location beyond the parent.
A date exclusion requires a local window or snapshot conflict. A date in
prose alone cannot trigger one. Partial coverage or uncertainty can move a
recommendation to a lead. Warnings are appended to existing limitations and
passed to answer generation. A record can still qualify on another step. The checks
interpret metadata and do not inspect source geometry. A model may still
misread dates or confuse aggregate data with local coverage.

The local checks run even when no model call remains. Additional calls
prioritize comparisons, then plan order, with one call reserved for the
answer. A skipped, unavailable or duplicate model assessment leaves the
local result intact. Budget exhaustion still propagates. Reviewer-only
replays have more room than live conversations that also need planning.

### Recommendations and research leads

In hybrid discovery, `evidence_groups.recommendations` contains each record
with a supported assessment for at least one research need.
`evidence_groups.leads` contains each remaining record with a partial
assessment. A record appears once, with its verified catalog excerpt, link
and available preview. See `steps[].assessments` for its contribution and
limitations on each need. Support for one need does not imply that the whole
project is covered. Rejected and unchecked assessments never qualify a record.

Only recommendations supply evidence for the generated discovery answer or
its fallback citations. Numbered `citations` can be a subset of the recommendations.
With leads alone the server returns a results reply and skips answer generation.
The chat shows the first lead with its limitations and lets the reader expand
the rest. When a previous turn has groups, send their ordered IDs as
`recommendation_ids` and `lead_ids` in history alongside `citation_ids`.
The server rechecks eligibility before inspecting a previous record. Earlier
turns with citations alone still work. Replies outside grouped discovery can
have a null `evidence_groups`.

### Replaying hybrid reviews

Run from the backend with the original numbered case files, two independent
structured captures in `extractions/a` and `extractions/b`, and corresponding
hybrid captures in `reviews/a` and `reviews/b`. Each review file has the same
name as its case file. The trace binds each saved model response to a digest
of the instructions, input, schema name and options. Do not include credentials
in review captures. Replay with the code revision that produced the trace.
To isolate retrieval changes, score frozen prior selections separately from
a control that runs the previous reviewer over the extended pool with the same
review limit. Report how many newly selected records have no judgment. They
are excluded from judged precision and cannot increase known-item recall.

```sh
python -m scripts.benchmark_hybrid /tmp/cases /tmp/extractions /tmp/reviews /tmp/judgments.json /tmp/hybrid-scores.json
```

Use `--components` for captures from the experimental component reviewer.
Append `--tiers` to score recommendations, leads and their union with the same
relevance pool and project denominators. The combined score includes the original
record–need decisions. The transition table counts each reviewed project–record
pair once, including pairs excluded in both runs. The score measures selection
before the answer model chooses which recommendations to cite. Changing the
presentation alone should leave the combined selection unchanged.

The offline command verifies the calls, rebuilds all eligibility decisions
and fails on a missing response, changed input, stale extraction or a result
that differs from the original capture. It uses the same project coverage,
selection overlap, decision agreement and relevance metrics as the paired
review benchmark. Two independent runs vary both requirements and
suitability judgments as well as the underlying evidence extraction.
The replay does not measure the separate effects of those changes.

### Default per-need review

After retrieval, the service sends each eligible record in its own structured
request with the research goal and only the source needs for which it was
retrieved. Each record starts its own passage numbering. The reviewer sees
no competing records, rankings or earlier verdicts. It must return one
decision per distinct eligible need. A shared record can support one need
and fail another. Each decision points to a local passage, except that a rejection
for insufficient evidence can omit the passage. The server recovers the
record, field and verbatim excerpt. OCR and internal coverage notes cannot
be selected. The passage splitter preserves initials, short abbreviations
and decimals. Within long sentences, 300-character windows overlap by up to
75 characters at word boundaries. An oversized individual token is split
at the hard limit. Each excerpt remains a contiguous substring of its field.

Identical labels and original terms share one decision within the same
place, date range, date role, numeric constraints and filters. Other needs
within that scope can receive a comparison hint when their subject terms
agree or local similarity reaches 0.75. This threshold is a heuristic.
The model still assesses each separately. If an affirmative decision fails
local subject validation, the service can recheck an accepted passage from
a related need on the same record. It requires the original material words
or independently corroborated terminology. A partial passage cannot rescue
a direct claim. The service preserves explicit rejections and never chains
recovered decisions.

Each step has an `assessments` list in candidate order. **How I searched**
shows these checks with links to the records. Each entry has an ID, title,
fit, reason code, plain-language detail and origin (reviewer, validation or
system). A verified passage adds its field and excerpt. The `semantic` flag
indicates that local phrase corroboration was necessary.

- `supported` and `partial` qualify for the answer. Partial sources carry a
  limitation such as geographic coverage, measurement or date range.
  They also require a `requirement` copied from the need or original term,
  `material` copied from a verified passage and a proposed research `use`.
  The server checks meaningful subject overlap or corroborated terminology
  and requires the action to name the material or requirement. These tests
  cannot establish that a suggested method will work with the downloaded data.
  The reviewer’s contextual rejections appear as **Background only** within
  **How I searched**. A failed contribution has a separate
  `component_unverified` reason and `validation_issue` for a missing
  contribution or limitation, unverified requirement, material or alignment,
  or an invalid proposed action. The service discards failed actions.
- After passage and subject validation, an affirmative assessment with a
  failed explanation may still supply a research input. The local check looks
  for a phrase shared by the original need and the selected passage. It
  requires two specific terms, or the complete single-subject request in a
  title, heading or field name. Wording repair also checks plural and separator
  differences or replaces an invalid action on already anchored phrases.
  Each repair copies both spans, generates a bounded instruction and repeats
  the contribution check. It records `repair` as `component` or `wording`.
  These sources stay partial with the original limitation. They do not
  increase direct counts. Explicit rejections and invalid passages cannot
  be repaired this way.
- `rejected` explains a mismatch such as a passing mention, wrong material,
  insufficient evidence or an unverified subject.
- `unchecked` identifies missing or duplicate decisions, invalid references,
  missing rejection reasons, unavailable metadata and interrupted reviews.
  The other records keep their own outcomes.

For a search with recorded probes, the default subject check looks for
specific terms in the title, subject headings, alternative titles or chosen
excerpt. It excludes the area, dates and generic words. If only the excerpt
supports a partial lead, the significant words in a multiword material
request must be present.

When the local encoder is configured, the reviewer also sees up to three
suggested passage numbers per target for the current record. The server
compares a cleaned initial term with up to 12 eligible excerpts and suggests
the highest scores with cosine similarity of at least 0.40. The reviewer still sees every
eligible passage. It distinguishes literal matches, equivalent terminology,
usable components and incidental references. Incidental references are
discarded and components can earn at most partial credit.

When the wording check fails, the reviewer can identify two different phrases
for the same concept. The service verifies one phrase against
the need or original search term and the other against the cited passage.
Broadened search terms cannot establish this connection. Both phrases must
contain distinctive subject words after removing geography and generic terms.
A normalized vector dot product of at least 0.55 corroborates the correspondence.
Both thresholds are pilot heuristics. Similar concepts can still represent
different measurements. No extra remote call is required. Missing local
vectors leave the ordinary wording check in place. Neither route changes
candidate eligibility, source quotation checks or regional limitations.

Regional sources are limited to partial credit. Only accepted records,
their eligible target assignments and their associated previews or fields
go forward to the discovery answer. The linked shortlist still allows
researchers to explore excluded candidates. The source review can overstate relevance or
overlook candidates. In particular, a verbatim quote cannot prove that an old
dataset is current or that two sources are comparable.

- Each item in `steps` identifies the requested topic, tried terms and source IDs.
  The `fit` value is `supported`, `partial`, `missing` or `unchecked`. Missing
  means no qualifying evidence was verified in this sample. Unchecked means
  review was unavailable. Only interpret `count` as the supported source count
  when review completed. Outside sources are evaluated separately.
- Expand **How I searched** in chat to inspect the submitted terms, area,
  date bounds, facets and counts. The `probes` on each step distinguish catalog
  hits from shortlisted candidates. Asset retrieval can supply candidates
  even for a zero-hit term. A record can occur in multiple attempts. Counts
  are neither additive nor evidence grades.
- A combined shortlist has no single keyword total, so `catalog_total` is null.
  Its inspected count includes each record with at least one completed decision
  once. The linked total counts unique records in the shortlist.
- A zero-length filtered shortlist uses a random nonmatching ID in the existing
  visitor-scoped store to distinguish an empty result from an expired link.

The separate `method` is a suggested workflow. It does not establish coverage,
compatibility, observation dates or the presence of particular variables. Reviewed
guides can appear alongside citations, including when live lookup is disabled.
Only results returned by an adapter carry the retrieved label. Outside searches
can run per unresolved target and use controlled terms and recognized state names. Local names are checked against
returned titles on the server. No local place string is added to outbound queries.

### Inspecting sources and answering follow-ups

With research mode enabled, the API separates a new search from a request
to inspect a cited resource, discuss a preview or explain an analysis method.
A short structured routing call uses the current question and conversation
state. Explicit selections, pending place clarification and requests to check
a zero-result search use their existing paths. The model can refer to numbered
citations within one exchange. Its references are resolved locally against
the browser-supplied history. Current theme filters, the current search or the
visitor-bound shortlist, and publication checks still apply. An unavailable
selection cannot be replaced by another record from the conversation.

Before the independent source review, the service reads up to eight candidates
in more detail, or twelve for hybrid review. For selected records it considers
up to five. Allowed fields
include descriptions, alternate titles, attribution, resource type, dates,
rights and licenses. A long description contributes the opening and a contiguous
passage chosen by word overlap. The size per description passage is 1,400
characters for discovery and 3,600 for inspection. For public-access records
only, the service checks the first 512 defined dictionary entries in ID order,
selecting up to two relevant definitions per discovery candidate or six per
inspected record. This is local text matching, separate from optional remote
embedding retrieval. Only selected public field names and definition excerpts
are used, excluding staff notes. This additional lookup has a three-second
limit. On failure the short catalog descriptions remain available.

Each reviewed step can carry `gaps`, short codes for unresolved evidence needs.
A reported limitation caps a finding at partial even when the quote is valid.
When multiple needs each have qualifying evidence, a separate comparison
receives only the verified excerpts and their assignments. It has five seconds
and cannot change any individual verdict. If comparison fails, the relationship
remains unverified. The comparison considers whether sources are interchangeable, incomplete,
in conflict, unverified or sufficiently documented for the task. The
`compatibility` array contains up to four locally worded checks shown under
**Using these sources together**. These describe the local record evidence.
Outside referrals are attached later and may provide additional options.
There is no downloaded-data join or spatial overlay in this check. A metadata
match does not prove that fields, geometry, vintage or units are compatible.

A follow-up asking for method advice can receive conditional guidance even
without usable catalog records. Source claims still require a verbatim excerpt
from a current record. OCR text alone is excluded. When a visual search and
a new search plan follow a routing call, the optional dictionary experiment
is skipped to leave room under the general call limit. The interactive spending
limit and separate offline evaluation limit still apply.

### Local evidence build

Install the backend visual extra and local Tesseract. For staged PDF guides
install Poppler's `pdftotext`. Set `CONVERSATION_MODEL_DIR` to a directory
containing `tokenizer.json` and `model_quantized.onnx` from
[Xenova/all-MiniLM-L6-v2](https://huggingface.co/Xenova/all-MiniLM-L6-v2/tree/751bff37182d3f1213fa05d7196b954e230abad9).
Copy the quantized file from the model's `onnx` directory. The local encoder
checks both hashes. Run from the backend directory.

```sh
python -m scripts.conversation_research
python -m scripts.conversation_research --apply
```

The inventory chooses 2,000 maps and 500 datasets, grouped across providers,
places, dates, types and description availability. Maps need a successful
preview state and datasets with dictionaries are prioritized. This is a
discovery sample. It cannot establish full collection coverage. Apply writes
a separate research index containing metadata, dictionary definitions,
preview OCR and approved staged passages. There are no remote model calls.
The Celery task `app.tasks.conversation_research.refresh_research` runs the same
incremental build. Rerun after source changes. Bump `RESEARCH_ASSET_VERSION`
to invalidate changed extraction logic or use `--force` to retry failed OCR.
Each passage records the parent, locator, confidence, revision, model version,
creation time and digest. OCR coordinates refer to the resized image.

For richer assets, set `CONVERSATION_STAGED_ASSETS` to a local directory of
reviewed public files. Supply a `manifest.json` array with entries like this
illustrative example, substituting the actual distribution URL and digest.

```json
[{"distribution_id":42,"source":"https://example.org/guide.pdf",
  "file":"guide.pdf","kind":"documentation","permitted":true,"sha256":"..."}]
```

The distribution ID, type and URL must agree with the current public record.
Use `documentation` for guides and codebooks, `image` for map images and
`iiif` with a numeric `canvas` for reviewed IIIF derivatives. The loader
accepts up to four files per record, 32 MiB each and 40 pages per PDF.
It reads local files only. No automatic downloads, raw data rows or arbitrary
patron URLs are ingested. Remove manifest permission when terms change and
rebuild. An absent manifest directory leaves cached previews and fields usable.

### Outside research and cost controls

With `CONVERSATION_EXTERNAL_ENABLED=true`, a checked opt-in on the request
allows official sources on gaps and requests for help elsewhere. The chat
checkbox is on initially and can be cleared before sending. Only controlled
topic terms, recognized state names and validated years may leave the service.
The Library of Congress and USDA Census of Agriculture adapters work without
credentials. Data.gov and USDA Quick Stats are optional and require their own
server credentials. See the [Data.gov catalog API](https://resources.data.gov/catalog-api/)
and [Library of Congress API](https://www.loc.gov/apis/json-and-yaml/requests/).
Adapters time out independently. Retrieved links carry `retrieved=true`.
The server checks retrieved titles against both the applied location and
the original areas, plus the controlled search terms and project vocabulary.
Local place names stay on the server. A provider record can be excluded when
its title omits an area, uses different terminology or covers only one of
several requested places. Static topical guides remain separate offline
referrals. The service avoids automatic generic catalog referrals on empty
searches and suppresses US guides for identified foreign regions.
Neither kind of recommendation contributes to local totals.

`CONVERSATION_BACKFILL_USD` defaults to zero and is a cumulative limit separate
from the daily chat ledger. Review dry-run estimates and obtain approval before
raising it. The image estimate is a planning scenario based on encoded size.
The actual reservation uses the input payload. Offline dictionary, caption
and research evaluation jobs use this counter. The interactive dictionary
experiment is independently gated by `CONVERSATION_DICTIONARY_ENABLED`.

### Research evaluation

Run `python -m pytest tests/services/test_research_planning.py` from the backend
to exercise the planner, ambiguous geography, date intersections, context,
evidence checks and optional lookups using synthetic cases without model calls.

The six sets of student projects in `backend/tests/fixtures/research_projects_v*.json`
have ten initial questions and ten fixed follow-ups apiece. The first development
set is v3, followed by v4 through v8. The ten v8 pairs were frozen before
the terminology changes. Future
generalization tests should use unseen prompts frozen before implementation.
The planner and reviewer never load these fixtures.

#### Independent retrieval benchmark

Run the first command from the backend with the local catalog, search indexes
and the same optional local models for each run. Use a new output name each
time. The other commands score saved rankings without services.

```sh
python -m scripts.benchmark_retrieval --collect /tmp/current.json
python -m scripts.benchmark_retrieval --score /tmp/current.json
python -m scripts.benchmark_retrieval --score /tmp/current.json --baseline /tmp/previous.json
```

The 50 cases in `research_replay.json` freeze previously planned needs, areas,
date roles and applied filters. One unresolved clarification has no plan and
is marked skipped. Replay uses no planner, model refinement, remote embedding,
review or answer call. It measures the retriever with fixed inputs, including
deterministic retries. It does not reconstruct the original live conversation.
Compare runs against the same catalog snapshot and check degraded counts.
When retrieval changes, compare the entire pipeline against the earlier
run and also compare both reviewer versions on identical updated packets.
Report records that reach review separately from records selected by the
reviewer. Check agreement on shared candidates only for comparable needs.
Similarity alone cannot establish that two research needs are equivalent.

`research_relevance.json` contains provisional record judgments pooled from
prior runs. Grades 0 through 3 mean irrelevant, contextual, useful component
and direct evidence. Grades 2 and 3 count as known positives. The original
pool has 87 judgments and 46 positives on 25 projects. New records are
unjudged. Missing positives for a project cannot establish a catalog gap.
Have staff assess new candidates blind before revising the pool and rescore
both runs against the same version. These are regression cases, not a holdout.

Each saved row names the project and lists ordered, unique IDs per stage.
The scorer reports the number of projects with a positive, first-place hits,
mean reciprocal rank (zero for misses), and the fraction of all known positive
records found. Counts of returned and unjudged records include all projects.
Retrieval has up to 30 slots, review up to eight or twelve in hybrid mode. Per-project first ranks and
paired gains and losses identify where useful evidence disappeared.

### Comparing component checks offline

Run from the backend with frozen project packets and validated decisions.
The directory contains one `caseNN.json` per project with `project`, `ids`,
`records` and `steps`, and one `singleNN.json` with the original stage lists,
`direct` and pre-recovery `assessments` including one-based `target` numbers.
Keep record order and exact excerpts. Pass the same judgment pool for each
comparison. The output file must be new.

```sh
python -m scripts.benchmark_components /tmp/frozen /tmp/judgments.json /tmp/ablation.json
```

This replays the baseline, component recovery alone, wording repair alone,
malformed-only retries and all three together. It checks baseline selections
and scores project–record pairs once. Precision excludes unjudged selections.
Recall uses all known positives. Pooled F1 uses those same denominators.
The retry comparison restores the recorded original rejection code when a
non-malformed retry ran. It cannot simulate additional calls. On legacy
validation failures only the verified excerpt survives. The replay marks the
cause unknown and uses a documentation gap if the limitation was lost.
Save the pre-recovery decisions for new runs so the issue and limitation
are preserved. Score a fresh review separately to expose model variation.

### Comparing repeated reviews

Use two independent captures from the same packets in the component benchmark
format above. Keep the question, model, record field order, review prompt,
source needs and candidate order fixed. The script checks the supplied packets
and target assignments. Confirm model and prompt provenance separately.

```sh
python -m scripts.benchmark_consistency /tmp/first /tmp/second /tmp/judgments.json /tmp/paired.json
```

The report applies the prior component rules, current local facts and a
separate offline heading experiment to both captures. The experiment tests
whether a failed contribution can be grounded in another heading of the
same record. The interactive service does not use that fallback.

- Project coverage counts projects with a useful selection among projects
  with any known positive. Stable coverage requires a hit in both runs.
- Record agreement includes shared rejections. Selection overlap (Jaccard)
  divides the shared selected set by the union. Useful overlap restricts
  both sets to known positives.
- A decision is one project, record and target. Eligibility changes when
  only one run returns supported or partial. Fit agreement also distinguishes
  partial from supported and rejected from unchecked.
- The same passage requires identical field and excerpt. Missing or invalid
  passages are counted separately. Report eligibility changes within each
  group. A changed passage does not prove it caused the verdict change.

Validated decisions reflect both the model and server. For a raw comparison
use `raw_decisions(case, calls)` on each capture and `compare_decisions` on
the two returned indexes. Each call has the server-bound `id`, a `retry`
boolean and the original numbered `decisions`. The helper compares initial
calls only, resolving passage numbers within the saved record.
The offline commands make no provider calls.

### Scoring contributions to specific steps

For `python -m scripts.benchmark_hybrid`, use `--step-review` when the
captures include the optional step checks. Use `--scope` for captures with
the geographic and temporal checks. Match `--components` to the
record reviewer independently. Add `--step-judgments PATH` to either
baseline or experimental runs for comparable component scores.
Supply a JSON list of objects with `project`, one-based `target`, record
`id` and integer `grade`. Obtain a separate judgment for each reviewed
pair using the same 0–3 relevance rubric applied to that target alone.
Duplicate, extra or missing pairs fail scoring. Grade the full packet
without showing reviewers the system verdicts or project-level grades.

The additional `steps` section uses the same metrics with a project and
target as the unit of coverage. A record accepted for a different need
does not count. Only reviewed pairs are in this pool, so it cannot measure
retrieval misses. `by_grade` separates repeat acceptances, changes and
repeat exclusions. Keep these results separate from project-level scores.

### Replaying independent structured extractions

Run from the backend with the same local encoder revision in both runs.
Supply the frozen case directory and two independently captured extraction
directories. Each contains files named by the digest portion of the
evidence key with a JSON object containing `key` and `result`. The
`result` follows the `Extraction` schema. Keep these captures separate
from any relevance judgments and skip cache reads when collecting a pair.

```sh
python -m scripts.benchmark_structured /tmp/cases /tmp/a /tmp/b /tmp/judgments.json /tmp/structured.json
```

The offline scorer uses the same consistency and coverage metrics as the
paired reviewer benchmark. It replays each capture in reverse project order
after clearing the local vector cache and requires identical results.
This tests deterministic evaluation separately from agreement across
independent extractions. Missing captures or incomplete reviews fail the
benchmark. The destination must be new.

### Paid project evaluation

For the separate paid project evaluation below, set
`CONVERSATION_EVALUATION_ENABLED=true` only in the local evaluation process
and use the full cohort. This adds eligible ID lists to the reply and writes
`rankings.json` for all opening questions. With `--cohort all`, score the
additional `rankings-original50.json` file against the fixed 50-project
benchmark. The ten new projects have no frozen relevance judgments.
The optional `semantic_ids` list identifies records retained only through
phrase corroboration when replaying the same reviewer choices through
the wording check. This comparison cannot measure the effect of changing
the prompt or highlighting passages. Rankings also include IDs retained
by the reviewer and IDs shown as citations or image leads. Live rankings
include per-target record IDs, fit, origin and reason codes without excerpts.
A displayed ID
does not establish that the generated answer is accurate. Use the separate
answer rubric below. Leave tracing off in normal use.

#### Grading answers

From the backend directory the optional paid
`python -m scripts.evaluate_research --projects /tmp/project-review --cohort all`
collects all 60 projects in a new folder using the offline budget. Omit
`--cohort` to keep the original ten-project run. Select one version from v3
through v8 or use `--cohort original50` for the previous five sets. Score the
original 50 and v8 separately to distinguish paired changes from performance
on new prompts. The scorer recognizes earlier full-cohort manifests by their
exact prompt digest. Add
`--allow-external` to include enabled agency adapters. The collector calls the
service directly. To measure end-to-end latency, replay the same questions
through the pilot streaming endpoint and time the final event.

Score the initial answer separately. Strong means enough suitable evidence
to start, partial means a concrete lead with a major gap, and miss means no
usable starting point. A generic portal link earns no credit. Check coverage,
access, measurement dates and cited fields against the records. Keep corrections
on the second turn separate. These are development examples and cannot estimate
the success rate for unseen requests.

For project reviews, record `grade` as `Strong`, `Partial` or `Miss` on the
first turn. Write an `assessment` for each turn. The optional first-turn
`failure_stage` is the main observed gap. Use `planning`, `geography`, `time`,
`retrieval`, `review`, `answer`, `coverage` or `unknown`. A failed search
alone does not establish a collection gap. Keep the manifest with the review
files. It identifies the ordered prompt pairs by digest. A baseline may cover
a subset of the current cohort. The scorer matches both questions verbatim
and rejects missing or duplicate project pairs.

```sh
python -m scripts.evaluate_research --score-projects /tmp/project-review
python -m scripts.evaluate_research --score-projects /tmp/project-review --baseline /tmp/previous-review
```

Scoring runs offline. It also accepts a JSON export containing `projects` with
the fixture pair, grade, assessment, follow-up assessment (`follow_up_assessment`)
and two response objects in `turns`, each including its question and final event
time in seconds. It reports paired changes, gaps, search attempts, latency and
token costs. It separately counts initial replies with compatibility checks
and follow-ups reusing a cited record ID. Citation reuse can be useful for
inspection and counterproductive for a request to change sources. The follow-up question count includes both explicit clarification responses
and answers ending in a question mark, even when the response status is
`results`. These diagnostics do not change a project's grade. Follow-up status describes routing only. Review the text for intent
preservation. Keep direct service timings separate from streamed client timings.
Record interrupted diagnostic runs independently from completed comparisons.

Run `python -m scripts.evaluate_research` to validate 100 questions and 30
multi-turn scenarios offline. After approval, enable research mode and use
`--collect <new-directory>` for a paid run. Keep generated artifacts outside
the repository. Share only the shuffled `*.review.json` files with judges.
Grade each record 0 (irrelevant), 1 (context), 2 (useful), or 3 (direct).
Check preservation on each follow-up, citation grounding on each cited answer
and the corresponding Results count. Record booleans in `preserved` and
`grounded` and an integer in `linked_total`. Use `--score <directory>` with
the corresponding private keys. The score compares the same interpreted
catalog query with the shortlist. Check links while shortlists remain valid.

Proposed expansion thresholds are 95% preserved follow-ups, 95% grounded
cited answers, 100% linked totals, 25% relative improvement in nDCG@10 and
p95 time to preliminary local results of two seconds or less. Review failure
cases by query type before expanding. Unit tests alone cannot satisfy these gates.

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
the sample. The offline allowance covers captions and batch embeddings.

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
suggestions appear separately in the original pilot. Research mode also considers their parents when forming the shortlist.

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
