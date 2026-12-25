# Twiggy Genie

Order a simulated meal from a browser or an MCP client. Both use the same eight tools and the same saved cart. The catalogue covers 120 restaurants and 3,000 dishes across six cities.

[Architecture](ARCHITECTURE.md) · [Deployment](RENDER.md) · [Configuration](.env.example)

## How it works

![The web agent and external assistants share one authenticated MCP gateway. Groq proposes actions and commerce enforces the rules.](docs/diagrams/system.svg)

A customer can change “one paneer dish” to “make it two” without repeating the search. Genie checks which dish the customer meant and whether the cart has changed. Before placement, commerce recalculates the quote and checks the customer’s approval against it.

| Follow a request | Inspect a failure | Operate the service |
| --- | --- | --- |
| [Agent decisions](ARCHITECTURE.md#agent-decisions) | [Two tabs editing one cart](ARCHITECTURE.md#concurrent-edits) | [Data model](ARCHITECTURE.md#data-model) |
| [MCP call sequence](ARCHITECTURE.md#mcp-sequence) | [Expired quotes and budget limits](ARCHITECTURE.md#checkout) | [Deployment](ARCHITECTURE.md#deployment) |

## Try a conversation

Create a test account in the web app with a unique email and password. Set your city, address, diet, allergens and budget. Sign out and sign back in with those credentials to test cart recovery. Each reviewer can create a separate account. There is no shared password.

1. Ask “Find spicy vegetarian food under ₹300 within 30 minutes, no peanuts.”
2. Inspect the tool trace. If several dishes match, select one. If none match, decide which preference to change.
3. Say “Make it two.” Check the new total. A higher quantity can put the cart over budget.
4. Request checkout and review the quote. Say “no” to decline. Request a fresh preview before saying “yes”.
5. Track the simulated order. Cancellation is available before preparation starts.

The web app streams tool events and a final reply. It supports quantity edits and selected English and Hinglish requests for milder replacements. Tracking is on demand. Automatic tracking updates, voice, shared carts and preference learning are outside this release.

### When can I cancel?

![The demo accepts an order after 15 seconds and starts preparing it after 60. The database enforces the cancellation cutoff.](docs/diagrams/lifecycle.svg)

The demo clock is accelerated. A delivery estimate of 30 minutes does not give you 30 minutes to cancel. [How tracking works](ARCHITECTURE.md#tracking)

## Connect an MCP client

Set the base URL to the running service. For a local container use the following PowerShell example. The evaluator endpoint creates a fresh profile on every call.

```powershell
$base = "http://127.0.0.1:10000"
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

### Recorded results

These are local integration measurements from the evaluation milestone before the later UI and deployment changes. The live run used Groq with `openai/gpt-oss-120b`. Hosted performance remains unverified.

| Planner | Passed | Recorded violations | Mean tool calls | Mean latency | Estimated model cost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Live | 34/40 (85%) | 0 | 6.15 | 1,735.2 ms | $0.0113883 |
| Fixture | 34/40 (85%) | 0 | 6.20 | 627.5 ms | No provider calls |

Cases 5, 15, 20 and 29 returned off-target results. Case 34 found no match. Case 6 required manual injection review and counted as a failure. Zero recorded violations only covers checks implemented by the runner.

An earlier live run stopped when the model sent null for optional numeric filters. After the planner schema and validation changes, the failing biryani request passed and the full run completed. The remaining relevance failures need separate investigation.

## AI Usage Log

I used AI tools throughout development to explore technical
approaches, assist with coding, troubleshoot issues and improve
test coverage. I made the final implementation decisions,
configured the infrastructure and validated the application
through unit, integration and end-to-end testing.
