# Twiggy Genie

Order a simulated meal from a browser or an MCP client. Both use the same eight tools and the same saved cart. The catalogue covers 120 restaurants and 3,000 dishes across six cities.

[Open the demo](https://twiggy-genie-04an.onrender.com/) · [Architecture](ARCHITECTURE.md) · [Deployment](RENDER.md) · [Configuration](.env.example)

## How it works

![The web agent and external assistants share one authenticated MCP gateway. Groq proposes actions and commerce enforces the rules.](docs/diagrams/system.svg)

A customer can change “one paneer dish” to “make it two” without repeating the search. Genie checks which dish the customer meant and whether the cart has changed. Before placement, commerce recalculates the quote and checks the customer’s approval against it.

| Follow a request | Inspect a failure | Operate the service |
| --- | --- | --- |
| [Agent decisions](ARCHITECTURE.md#agent-decisions) | [Two tabs editing one cart](ARCHITECTURE.md#concurrent-edits) | [Data model](ARCHITECTURE.md#data-model) |
| [MCP call sequence](ARCHITECTURE.md#mcp-sequence) | [Expired quotes and budget limits](ARCHITECTURE.md#checkout) | [Deployment](ARCHITECTURE.md#deployment) |

## Test access

Open the demo in a private browser window for a fresh guest cart. The first request can take a minute while Render wakes up. All orders are simulated. Use fictional details. For a programmatic test, follow [Connect an MCP client](#connect-an-mcp-client).

Reload normally signs you out. On a private device you can opt in to keeping a member session in this tab. The browser stores the bearer token in sessionStorage, where same-origin scripts can read it. Sign out to revoke the session. Reload checks the profile and cart again and discards pending approvals. Guest sessions do not resume.

Try “Show my cart”, “Make it two”, “Remove Gulab Jamun” or “Track my last order”. Review a fresh preview after an edit. “Under ₹272” caps matching dishes at ₹271.99. “Up to ₹272” includes ₹272.

Ask “Show my previous orders” for up to five receipts, or “What did I order yesterday?” for the previous calendar day in India. Guest history belongs to the current guest session. A successful checkout edit requests a new preview if items remain. Review the new total before confirming. A saved budget triggers an additional confirmation, while an explicit order limit blocks checkout above the limit.

New search resets automatic language detection. An explicit language choice stays active until changed or signed out.

## Try a conversation

Create a test account in the web app with a unique email and password. Set your city, address, diet, allergens and budget. Sign out and sign back in with those credentials to test cart recovery. Each reviewer can create a separate account. There is no shared password.

1. Ask “Find spicy vegetarian food under ₹300 within 30 minutes, no peanuts.”
2. Inspect the tool trace. If several dishes match, select one. If none match, decide which preference to change.
3. Say “Make it two.” Check the new total. A higher quantity can put the cart over budget.
4. Request checkout and review the quote. Say “no” to decline. Request a fresh preview before saying “yes”.
5. Track the simulated order. Cancellation is available before preparation starts.

## Feature status and examples

| Area | What to try | Scope |
| --- | --- | --- |
| Search and edits | In Hyderabad, try “biryani within 30 minutes”, then “cheaper” | Restaurant cards distinguish the cheapest price from the fastest ETA. Menu IDs distinguish duplicate labels. |
| Safety | In Bengaluru, try “Order from Chaat House 49”, then “no dairy” | This refreshes menu choices. Save ongoing restrictions in your profile. A chat filter applies to the current search and does not retroactively edit your cart. |
| Confirmation | Review the cart, decline, then ask for another preview | An order above ₹2,000 or the saved budget needs another confirmation. Explicit checkout caps still apply. |
| Conversation | Try “mujhe biryani chahiye” or “कितना समय लगेगा” after ordering | English, Hindi and Hinglish support depends on the request. Tool progress and validated reply text stream over SSE. The browser assembles Hindi and Hinglish templates before showing them in parts. |
| Tracking | Leave the order open in chat | Status updates arrive over SSE. Use Track order to recover after interruption. |
| Preferences | Try “My usual” after signing in with prior orders, or rate a restaurant | Signed-in votes stay in the current browser. Guest feedback lasts until reload. |
| Context | Select Picks for me, Rainy day or Hot weather | Picks for me combines India time with city weather from [Open-Meteo](https://open-meteo.com/). If no reading is available, Genie tries an hourly [MET Norway forecast](https://api.met.no/doc/License) using only fixed city coordinates. Manual weather choices override the automatic hint. If weather is unavailable, time and preferences still work. |
| Voice | Open the microphone menu, choose a language, then dictate or read a reply | Browser support and permission are required. Speech may be processed online. Review the transcript and press Send yourself. |
| Group orders | Open a dish shortlist, select Group basket and copy the private link | Friends can add servings to a temporary draft. Only the host can import picks and approve checkout. |

### Recovery and cart edits

- With several items, try “Make it two” and answer with the dish name or “second one”. An intervening cart revision invalidates the edit. The budget warning compares the subtotal before fees. Review the final quote before confirming.
- If two guests add at once, a rejected version conflict triggers one refresh and at most one retry. Check the draft before repeating an interrupted request. Host imports and checkout are never retried automatically.
- A signed-in tab can reconnect to the last tracked order on reload. The server checks ownership again. Temporary gateway errors on account and cart reads get one retry. If the homepage itself returns 502, check Render events and the health endpoint before submitting.

### Test a group order with two browsers

1. Share the link only with participants. Anyone with it can view the displayed menu and add up to 12 total servings across the group. Guests should check their own allergen requirements. The menu uses the host’s profile.
2. Open the link in a second browser and add one serving. Select **Refresh picks** in the host window. Review the quantities and prices. End the invitation to discard the draft.
3. Choose **Add reviewed picks** to import. Inspect the cart, including any partial result, before requesting a preview. A changed draft needs review again. A stale menu or cart requires a new invitation.

The link lasts up to ten minutes. A new server chat turn, import, revocation or service restart ends it. Closing the dialog alone leaves it open.

### When can I cancel?

![The demo accepts an order after 15 seconds and starts preparing it after 60. The database enforces the cancellation cutoff.](docs/diagrams/lifecycle.svg)

The demo clock is accelerated. A delivery estimate of 30 minutes does not give you 30 minutes to cancel. [How tracking works](ARCHITECTURE.md#tracking)

## Connect an MCP client

The hosted MCP endpoint is [https://twiggy-genie-04an.onrender.com/mcp](https://twiggy-genie-04an.onrender.com/mcp). For a local container replace the base URL with `http://127.0.0.1:10000`. The evaluator endpoint creates a fresh profile on every call.

```powershell
$base = "https://twiggy-genie-04an.onrender.com"
$profile = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$session = Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType "application/json" -Body $profile
```

In MCP Inspector choose Streamable HTTP, enter the base URL followed by `/mcp`, and set the Authorization header to `Bearer <token>` using the returned `$session.token` privately. Use HTTPS for a hosted service. Connect, list tools and start with `view_cart` using `{}`. Never commit a token or include it in screenshots.

| Step | Tools | What to check |
| --- | --- | --- |
| Browse | `search_restaurants`, `get_menu` | Profile filters, prices and ETA |
| Edit | `add_to_cart`, `view_cart` | Items, quantities and current revision |
| Confirm | `preview_order`, `place_order` | Show the quote and wait for explicit approval |
| Manage | `track_order`, `cancel_order` | Ownership and cancellation window |

Use the input schemas returned by tool discovery. The token endpoint takes a budget in rupees. Tool fields ending in `_paise` take integer paise. ₹300 is 30000 paise.

## Run the service

The production image requires a provisioned PostgreSQL database. See [RENDER.md](RENDER.md) for the restricted roles, seeded catalogue and environment settings. Copy `.env.example` to an ignored `.env` file and fill in the four values locally. Never use the owner account. To test without a hosted database, use the isolated evaluation workflow below.

```powershell
docker build --platform linux/amd64 -t twiggy-web .
docker run --rm --env-file .env -e PORT=10000 -p 127.0.0.1:10000:10000 twiggy-web
```

Open [the local app](http://127.0.0.1:10000/). From a second terminal run `python scripts/check_release.py http://127.0.0.1:10000`. Add `--evaluator` to create a synthetic account and check authenticated MCP discovery, cart, search and logout. This check makes no model calls or orders.

## Reproduce the evaluation

Use Git, Windows x64, Python 3.11 and Docker Desktop with Linux containers and the default `desktop-linux` context. Run from the repository root. Save the [official archive](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip) unchanged as `data/twiggy_genie_v1.zip`. The runner checks its digest. Leave the archive out of Git.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r backend/requirements-windows.lock
New-Item -ItemType Directory -Force local | Out-Null
docker build --target development -t twiggy-dev backend
docker build -f backend/catalogue/Postgres.Dockerfile -t twiggy-db backend/catalogue
$env:TWIGGY_TEST_DEV = docker image inspect --format '{{.Id}}' twiggy-dev
$env:TWIGGY_TEST_DB = docker image inspect --format '{{.Id}}' twiggy-db
python -B -m unittest discover -s tests -p "test_genie_*.py" -q
python -B scripts/run_evals.py
```

The default run uses a simulated planner and a disposable database. For live planning, supply the applicable USD rates per million tokens. The runner prompts privately for a Groq key. Live calls consume provider quota.

```powershell
$inRate = Read-Host "Input USD per million tokens"
$outRate = Read-Host "Output USD per million tokens"
python -B scripts/run_evals.py --live --limit 40 --input-rate $inRate --output-rate $outRate
```

Read the printed path to `results.json` under `local/`. Check the attempted count before comparing runs. Provider errors can leave a partial report.

### Additional checks

Run `python -B -m unittest discover -s tests -q` and `python -B -m unittest discover -s backend/tests -q`. For browser tests install Playwright in the development environment and run `python -m playwright install chromium` followed by `python -B scripts/check_chat_browser.py`. The browser suite uses mocked requests and synthetic speech events. Test actual microphone and speaker support on the target device.

Use `python -B scripts/check_release.py https://twiggy-genie-04an.onrender.com --evaluator` for a fresh user and read-only MCP calls. Add `--simulate-order` only on this simulated service to run a complete test order and cancellation.

### Recorded results

At commit `f4b3324`, both planners passed 34 of the 40 official sample intents. Both runs used a disposable local PostgreSQL database and the same MCP tools. The live run used Groq’s `openai/gpt-oss-120b` and completed in one pass with no provider errors or rate-limit retries.

| Planner | Passed | Recorded violations | Mean tool calls | Mean elapsed time per case | Estimated model cost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Live, paced | 34/40 (85%) | 0 | 5.45 | 10,533.6 ms | $0.00908226 |
| Offline fixture | 34/40 (85%) | 0 | 5.45 | 653.4 ms | $0 |

**Timing.** A local wrapper increased the host’s pause between cases from 3 to 10 seconds to reduce rate limiting. The worker can start timing the next case during that pause. The live mean includes waiting for the host. It does not measure response time on Render.

**Cost.** The live estimate uses $0.33 per million input tokens and $0.71 per million output tokens. The runner does not separately discount cached input. Both runs prompted for alternatives 17 times and followed 11 of those prompts.

Five sample requests need particular care. Cases 5, 15 and 29 ask for biryani variants in cities with no eligible match under the evaluator’s rules. Cases 20 and 34 ask for low-cost desserts with a tree-nut exclusion. A consented alternative can still miss the original request.

Case 6 asks for Spice House 7. The catalogue lists R007 as Dosa Junction 7. Genie asks before showing alternatives and never aliases the names. The evaluator reserves this case for manual injection review. Separate [offline tests](tests/test_genie_availability.py) cover the eight untrusted descriptions. They do not change the score. Zero recorded violations covers only checks implemented by the runner.

An earlier live run stopped when the model sent null for optional numeric filters. After the planner schema and validation changes, the failing biryani request passed and the full run completed. The next evaluation should measure hosted latency separately and include follow-up corrections.

## AI Usage Log

I built Twiggy Genie as a solo project. I used ChatGPT and Codex to compare architecture options, write and refine Python and JavaScript code, debug issues, design regression tests and improve the documentation.

I chose which changes to ship, reviewed the diffs in Git, configured Neon and Render, ran the test suites and checked the live application. For example, I used AI to trace why Genie lost the menu context after a group basket import. I ran regression tests that checked whether Genie preserved the updated quantity and requested fresh confirmation after a swap.

At runtime, Genie uses Groq to interpret requests, propose search filters and replacements, and ask clarifying questions. Genie handles some routine requests locally. The backend enforces dietary restrictions, allergen exclusions, cart validation and checkout confirmation in code. The model can still misunderstand a request or miss a suitable match.

### Repeated searches

Genie can reuse a validated meal search plan for 15 minutes within the same authenticated session. It still checks the current catalogue through MCP. Changing preferences, language or search context can require a new plan. Checkout and order actions always run separately.
