# Twiggy Genie architecture

**Who decides what gets ordered?** The planner proposes search filters or a swap. The customer chooses an item. Commerce checks the saved profile and current catalogue, builds a quote and accepts a valid confirmation once. The same checks run when an external assistant bypasses the web interface.

[System](#system) · [Agent](#agent-decisions) · [MCP](#mcp-sequence) · [Data](#data-model) · [Concurrency](#concurrent-edits) · [Checkout](#checkout) · [Tracking](#tracking) · [Deployment](#deployment) · [Tests](#verification)

## System

![Browser chat and external clients share one authenticated MCP gateway. Groq returns proposals and PostgreSQL stores order state.](docs/diagrams/system.svg)

The browser sends a turn to `POST /api/genie/chat`. Genie opens an MCP connection to the loopback address using the caller’s bearer token. The browser requests SSE text deltas after the server validates the complete reply. Tool events arrive during execution. Only the final reply enables actions. This streams prepared text, without exposing raw model tokens. The trace identifies the tool and its progress without copying raw tool arguments or results into the event log. Account and cart HTTP routes also serve the browser directly.

External clients call `/mcp` using Streamable HTTP. The gateway validates the session, removes the authorization header before invoking the SDK and holds the token in request-local context. Tool arguments cannot select a different account. Missing or invalid credentials return HTTP 401. A database error during session validation returns HTTP 503.

[Chat transport](backend/genie/web.py) · [SSE frames](backend/genie/tool_stream.py) · [MCP gateway](backend/commerce/gateway.py)

## Agent decisions

![A current reply, matching cart revision and unambiguous item are required for a quantity change.](docs/diagrams/decisions.svg)

A reply is meaningful only within the session, chat and turn that displayed the choice. For “make it two”, Genie reads the cart before deciding whether to ask a question. If the cart contains two different dishes, it asks which one to change. If there is one dish and its quantity is already two, Genie can answer without a write.

Search planning has a separate boundary. The validator checks the tool name and required constraints. If the first search returns nothing, Genie may remove inferred dish or cuisine filters when neither was required. It keeps the safety and price constraints, labels alternatives and waits for a selection. This can still produce an irrelevant suggestion. The [evaluation results](README.md#recorded-results) count those failures.

[Conversation controller](backend/genie/shopping.py) · [Search validation](backend/genie/search_plan.py) · [Quantity edits](backend/genie/quantity.py)

### Ranking and voice

[Recommendation ranking](backend/genie/recommendations.py) starts with eligible restaurants. It combines matching menu depth, affordability, rating, ETA, recent orders and variety. Explicit skips remove candidates. Feedback and time of day adjust ranking. Picks for me uses fixed city coordinates with [Open-Meteo](https://open-meteo.com/). Precipitation takes priority over heat (32 °C or above). Results are cached for 15 minutes per city, with a 60-second cooldown after failure. HTTP 429 pauses requests across all cities in this worker for the Retry-After interval (minimum 60 seconds, default 15 minutes). During failures or simultaneous lookups, readings under one hour old are labelled as cached. When no recent reading exists, Genie tries the current hourly forecast from [MET Norway](https://api.met.no/doc/License) with its own cache and rate limit. Only the city centre is sent. If both providers fail, ranking falls back to time and preferences. Manual weather hints take precedence. They cannot change a dietary constraint.

Voice recognition fills the message field. The browser waits for the customer to submit it. Playback reads the rendered reply and choices on request. Browser speech services can require network access. Typed input remains available.

### Shared basket

The [group routes](backend/genie/groups.py) store one draft per active chat in memory. The host authenticates with the existing session and supplies the current shortlist turn. A random invitation in the URL fragment allows viewing only the shared menu and contributing servings. The client sends the invitation in a POST body. It never shares the host bearer token.

Guest picks carry the version the guest saw. The single worker checks and increments it without awaiting between those operations. The owner reviews the same version, then import consumes the draft before any network call. Fresh MCP cart and menu reads check revision, eligibility and prices. Every selected line uses the next expected cart revision. A concurrent edit can stop import after an earlier line succeeded. The browser asks the host to inspect the cart. No automatic retry occurs. Checkout still requires an independent preview and approval.

Drafts are limited to 12 servings and ten minutes. A participant can fill a draft, so the host can discard it. Draft expiry and server restarts require a new invitation. Multiple workers would need shared storage and atomic version checks.

## MCP sequence

![An example conversation using all eight MCP tools. The client presents the quote and waits for a yes before calling place_order.](docs/diagrams/tools.svg)

This example assumes one approval is sufficient. A client can stop after any read. Genie saves at most three candidate dishes from the selected menu and checks the cart again when the customer picks one. A name or description from the catalogue is data, never authorization to execute a tool.

| Tool | Contract that matters to the client |
| --- | --- |
| `search_restaurants` | A restaurant’s lowest price and fastest ETA may belong to different dishes. |
| `get_menu` | Check individual dishes against the requested filters before displaying a choice. |
| `view_cart` | Read quantities and the current revision before editing. |
| `add_to_cart` | Supply `expected_revision`. The action can add, set, remove, clear or swap. |
| `preview_order` | Send explicit checkout limits. Keep the returned ID private and display the quote. |
| `place_order` | Send the current ID and `confirmed=true` after approval. Only `PLACED` means success. |
| `track_order` | Read the current state of an order owned by the caller. |
| `cancel_order` | Genie asks before cancellation. The database checks whether cancellation is still available. |

[Selection logic](backend/genie/selection.py) · [MCP integration checks](scripts/mcp_probe.py)

## Data model

![Core PostgreSQL keys and parent-to-child relationships across the commerce and catalogue schemas.](docs/diagrams/data.svg)

A cart stores quantities by dish ID. It resolves current prices when read. A placed order keeps its own quote and delivery address so subsequent edits do not rewrite the purchase.

| State | Storage decision |
| --- | --- |
| Account | A user has at most one profile. Saved allergens live in `profile_allergens`. Sessions use token digests. A member can opt into tab storage for the bearer token. Reload verifies the profile and reads the current cart, with no restored confirmation. Same-origin scripts can access tab storage, so the default is memory only. |
| Catalogue | `dish_allergens` records the many-to-many relationship. `catalogue_versions` identifies the seeded dataset. |
| Cart | One cart per user. Cart reads resolve names from the catalogue. Explicit edits consume the active turn before applying a revision-checked MCP change. A conditional confirmation cannot place an order. Tracking resolves the latest order ID for the authenticated user before calling the owner-checked tool. The composite key `(user_id, dish_id)` permits only one line for each dish in that cart. |
| Checkout | One replaceable preview per account. Unique constraints on the confirmation digest and `(user_id, cart_revision)` protect order insertion. |
| Conversation | The web worker keeps active shopping turns in memory. The schema also defines `genie_prompts` for prompt metadata. It does not restore a complete conversation after a restart. |
| Access | The catalogue reader handles discovery. The commerce role has restricted catalogue reads and writes to commerce tables. Row policies scope carts, previews and orders to the current user. |

The diagram selects the key relationships. It omits the supporting tables `profile_allergens`, `auth_limits`, `catalogue_versions` and `genie_prompts`.

[Catalogue schema](backend/catalogue/001_catalogue.sql) · [Identity](backend/commerce/001_identity.sql) · [Carts](backend/commerce/002_cart.sql) · [Orders](backend/commerce/004_orders.sql)

## Concurrent edits

![Both tabs read revision 7. Tab A commits revision 8. Tab B detects the mismatch under the row lock and refreshes.](docs/diagrams/concurrency.svg)

The cart revision answers “is this the state the customer saw?” The row lock makes the comparison and write indivisible for competing edits. Checking the revision only in the browser would leave a race between reading the cart and submitting the update.

When a swap fails validation, the original line remains. If a write times out, the client may have missed a successful response. Read the current state before deciding whether another edit is needed.

[Cart store](backend/commerce/cart_store.py) · [Swap logic](backend/genie/swap.py)

## Checkout

![Preview, consent, revalidation, optional second approval and atomic placement with explicit rejection paths.](docs/diagrams/approval.svg)

### What the customer approves

The quote includes line items, fees, delivery estimates and total. The service checks every line for availability, city, allergens and diet. It calculates travel as `ceil(3 × distance_km)` minutes at a simulated 20 km/h. For each restaurant it adds the longest preparation time to travel. With parallel deliveries, the latest arrival determines the order ETA.

Consider two ₹280 dishes and zero fees. The ₹560 total produces different outcomes depending on the request.

| Customer instruction or profile | Outcome |
| --- | --- |
| Explicit total cap of ₹500 | Preview fails. Approval cannot override the cap. |
| Saved default budget of ₹500, no explicit cap | A valid preview can proceed. Placement requires a second yes. |
| Saved default budget of ₹600, no explicit cap | One yes suffices if all other checks pass. |

A separate rule applies when the total is **strictly above ₹2,000**. At exactly ₹2,000, only an exceeded saved budget triggers the additional approval. Both rules together still require just one extra confirmation.

### Why the confirmation ID lives in code

1. **Issue.** A preview replaces the account’s previous one. The database keeps digests of the ID, session and snapshot, the explicit limits and a five-minute expiry.
2. **Revalidate.** Placement locks the profile, cart and preview in that order. It rebuilds the quote from current data and compares the snapshot, which includes the profile, quoted revision and catalogue items. A changed snapshot requires a new preview.
3. **Challenge if needed.** `AWAITING_EXTRA_CONFIRMATION` means no order was placed. Ask again, then send the original ID and the matching challenge ID after a new affirmative reply.
4. **Commit.** Consume the valid preview, insert the order, clear the cart lines and increment the revision in one transaction. If a step fails, the transaction rolls back.

Genie controls the conversation and recognizes the approval. Commerce verifies the credentials, flags and quote state. With an external assistant, the assistant must actually present the quote and obtain consent. A server cannot infer what a third-party interface displayed from a Boolean flag.

[Quote calculation](backend/commerce/preview.py) · [Preview storage](backend/commerce/preview_store.py) · [Placement transaction](backend/commerce/order_store.py) · [Approval state](backend/genie/conversation.py)

## Tracking

![Simulated status changes at 15, 60, 120 and 180 seconds. Only cancellation recorded before 60 seconds succeeds.](docs/diagrams/lifecycle.svg)

The simulator computes the normal state when a client reads an order. It uses the database clock and `placed_at`, so it needs no background scheduler and survives a worker restart. A cancellation is persisted. A database trigger checks the cutoff again at update time, even if the client still shows an earlier state.

After placement the browser opens a separate authenticated server-sent event stream at `/api/genie/orders/{order_id}/events`. The server reads the current state and sends updates. The browser distinguishes the original delivery estimate in minutes from the accelerated simulation countdown. Manual tracking can recover after a disconnect.

[Simulator](backend/commerce/lifecycle.py) · [Database cutoff](backend/commerce/005_tracking.sql)

## Deployment

![Single-worker Render deployment with separate Neon database roles, Groq planning and a liveness check.](docs/diagrams/deployment.svg)

The [Render configuration](render.yaml) targets one Linux container in Singapore. It uses the assigned service hostname for external MCP traffic and the loopback address for Genie. The [database settings](backend/catalogue/database.py) require full TLS verification and channel binding for cloud connections. Supply the four configuration values from [.env.example](.env.example) through the hosting dashboard.

**Why one worker?** Each worker would maintain a different conversation map. The current worker prunes inactive chats on subsequent requests after 15 minutes of inactivity and rejects overlapping turns in one chat. It limits active state to eight chats per session and 512 overall. Before scaling horizontally, move turn storage and the per-chat concurrency check into shared storage.

On restart, recover the saved cart and obtain a fresh preview. A cold start can delay the first response. See [deployment and recovery](RENDER.md) for release checks.

## Verification

| Question | Evidence to run or inspect |
| --- | --- |
| Does an ambiguous edit leave the cart alone? | [Quantity tests](tests/test_genie_quantity.py) and [conversation tests](tests/test_genie_shopping.py) |
| Can two edits at one revision both succeed? | [Concurrent MCP edits](scripts/mcp_probe.py) in the disposable PostgreSQL run |
| Do explicit caps include fees? | [Quote boundary tests](tests/test_preview.py) |
| Can a consumed quote or replaced challenge be reused? | [Placement and replay tests](scripts/order_store_probe.py) |
| Can a late cancellation slip through? | [Lifecycle tests](tests/test_lifecycle.py) and [tracking integration](scripts/tracking_store_probe.py) |
| Can guests bypass the host? | [Draft and isolation tests](tests/test_genie_groups.py) plus the Docker MCP probe |
| Is the hosted service usable? | [Release checks](scripts/check_release.py) plus a separate browser conversation and external MCP client test |

Run the [local evaluation](README.md#reproduce-the-evaluation) for the complete conversation workflow. A health check proves only that the HTTP process responds. The evaluator smoke test creates a synthetic account and exercises MCP without invoking Groq or placing an order.

### Repeated searches

Each worker keeps up to 512 validated search plans for 15 minutes. A digest separates authenticated sessions, location, budget, diet, allergens, limits, language, model and dialogue context. Whitespace, capitalization and sentence endings are normalized. Internal punctuation stays intact so ₹23.50 and ₹2350 remain distinct.

Concurrent matching requests can share a successful plan. Counters track hits, misses, joined requests and saved model calls. Every search still validates its arguments and queries MCP for current results. Clarifications, errors, restaurant results, cart operations, confirmations and orders bypass storage. The evaluation runner creates a fresh authenticated session per case, preventing reuse across cases.

The worker logs aggregate search plan counters on the first event of each type and every 25 requests. Search for `Search plan cache` in the service logs. Within one worker lifetime, divide the change in saved_calls by the change in requests to estimate the share of model calls avoided. This measures planner reuse, not billing. Worker restarts reset the counters.

For backup weather, Genie keeps up to 48 hourly forecast intervals per city. It selects the interval containing the current UTC time on each read. A missing hour falls back to the primary provider or time-based suggestions while the backup cache is valid.
