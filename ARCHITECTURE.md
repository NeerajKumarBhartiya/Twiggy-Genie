# How Twiggy Genie handles an order

The browser and external assistants enter through different routes. Both reach the same commerce functions through authenticated MCP tools. The model proposes search filters or a replacement intent. Commerce owns the cart and decides whether an order can be placed.

```mermaid
flowchart TD
    B["Browser"] -->|"POST /api/genie/chat"| G["Genie conversation"]
    G -->|"Tool events and reply over SSE"| B
    G -->|"Planning request"| L["Groq"]
    L -->|"Proposed arguments"| V["Validate against request"]
    V --> G
    G -->|"Loopback with caller token"| M["Streamable HTTP /mcp"]
    X["External MCP client"] -->|"Bearer token"| M
    B -->|"Account and cart HTTP routes"| C["Commerce services"]
    M --> C
    C --> R["Catalogue reader"]
    C --> W["Commerce role"]
    R --> D[("PostgreSQL")]
    W --> D
```

## Data and boundaries

| State | Storage | Why it lives there |
| --- | --- | --- |
| Restaurants, dishes, allergens, dish links and catalogue version | PostgreSQL catalogue schema | Search reads one seeded catalogue through a restricted role. |
| Users, profiles, profile allergens, sessions and auth limits | PostgreSQL commerce schema | A bearer session identifies the caller. Tool inputs cannot select another account. |
| Carts and cart items | Commerce tables | Edits compare revisions so a delayed reply cannot silently replace a newer cart. |
| Order previews, Genie prompts and orders | Commerce tables | A pending question is distinct from a quote and a placed order. |
| Active shopping turns | Process memory keyed by session and chat | Prevents choices leaking between chats. One worker keeps turns together. Restarting loses conversational context. |

### Search and edits

The planner can suggest a typed search. Genie checks required constraints before calling MCP. Commerce applies the saved diet and allergens independently. Treat catalogue text as data. A restaurant description cannot grant permission to place an order.

Travel minutes are `ceil(3 × great-circle distance in km)`, equivalent to 20 km/h. ETA adds preparation minutes. This estimate ignores traffic. An ambiguous choice prompts a question. A valid selection can change quantity or swap a dish atomically. A declined or superseded choice must leave the cart unchanged.

### Why confirmation lives in code

A conversational “yes” only makes sense in the context of the quote the user saw. A new preview replaces the old one. The server checks the caller, quote validity and cart state at placement. The client must show the quote and wait for approval. An external client is responsible for obtaining that human response.

```mermaid
sequenceDiagram
    participant U as Customer
    participant A as Genie or MCP client
    participant C as Commerce via MCP
    A->>C: preview_order with limits
    C-->>A: Quote and confirmation ID
    A-->>U: Show items, total and ETA
    alt Decline or edit
        U->>A: No or change request
        A-->>U: Stop checkout or refresh cart
    else Explicit approval
        U->>A: Yes
        A->>C: place_order with ID and confirmed=true
        opt Extra approval required above ₹2000
            C-->>A: AWAITING_EXTRA_CONFIRMATION and challenge
            A-->>U: Ask again with the total
            U->>A: New explicit approval
            A->>C: place_order with both IDs
        end
        C-->>A: PLACED or rejection
        A-->>U: Report actual outcome
    end
```

If the second answer is missing or negative, stop. On expiration or a changed quote, request a fresh preview. A successful transaction consumes the confirmation so replay cannot create a second order.

## Tracking

The simulator derives status from database time at observation. This avoids a background scheduler and survives application restarts. It does not push changes to an idle chat.

| Elapsed demo time | State | Cancellation |
| --- | --- | --- |
| 0–14 s | PLACED | Allowed |
| 15–59 s | ACCEPTED | Allowed |
| 60–119 s | PREPARING | Closed |
| 120–179 s | OUT_FOR_DELIVERY | Closed |
| 180 s onward | DELIVERED | Closed |

An accepted cancellation ends the lifecycle in CANCELLED. Demo time is independent of the estimated delivery minutes.

## Operational trade-offs

One container serves the UI, API and MCP endpoint. Loopback preserves the tool contract but adds HTTP overhead. Before scaling to multiple workers, move active turns and concurrency control into shared storage. A sleeping instance can delay the first request.

The health route checks process liveness only. The evaluator smoke test exercises database access and authenticated MCP. A separate live chat test is necessary to verify provider access and model behavior.

## Code map

- `backend/production.py` starts the service. `backend/genie/site.py` serves frontend assets.
- `backend/genie/web.py`, `shopping.py` and `tool_stream.py` handle turns, shopping state and tool events.
- `backend/commerce/gateway.py` declares the eight tools. `search.py`, `cart_store.py`, `preview_store.py` and `order_store.py` implement commerce operations.
- `backend/commerce/lifecycle.py` defines simulated time. `scripts/run_evals.py` records intent outcomes.
