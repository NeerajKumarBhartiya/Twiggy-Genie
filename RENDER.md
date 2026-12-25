# Deploy Twiggy Genie

One Linux AMD64 container serves the frontend, commerce API, chat and MCP.
Use one worker because active conversation turns live in memory. A restart
or idle spin-down clears those turns. Sign in again and review the saved
cart before starting another checkout. Orders are simulated.

## Before publication

Run the offline smoke test in the release package after the Docker build.
Review all tracked files and Git history for personal details, secrets and
dataset rights before making a repository public. The build context excludes
local records, Git metadata, tests and raw datasets. It does not remove them
from Git history. Never add credentials, even temporarily.

Use a previously initialized Neon database named twiggy. The application
does not provision tables or roles. Confirm that the restricted reader sees
120 restaurants and 3000 dishes and commerce_api has its intended grants.
Keep the owner login out of the runtime.

## Manual release

After approval, publish the reviewed branch and use the root render.yaml
as a Render Blueprint. Check the selected free plan and Singapore region
before applying. Applying creates a service and triggers its initial build.
Keep future deployments manual. Use the assigned onrender.com domain.
Provide four secret values in the dashboard, matching .env.example.
Use a direct Neon hostname without the port, scheme or -pooler suffix.
Map catalogue_reader to TWIGGY_DB_READER_PASSWORD and commerce_api to
TWIGGY_DB_COMMERCE_PASSWORD. Supply a dedicated GROQ_API_KEY.
Do not paste credentials into YAML, build arguments or chat.

Render supplies PORT and RENDER_EXTERNAL_HOSTNAME. The MCP allowlist
includes this service host and Genie loopback. Additional domains require
explicit configuration. The server ignores proxy headers. Rate limits can
therefore be shared by clients behind one proxy. Monitor provider usage.
Free services can sleep after 15 minutes idle. Test a cold start before
submission and check availability periodically through 31 January.

## Verification

Run python scripts/check_release.py https://YOUR-SERVICE.onrender.com
after startup. Health checks only verify that the app responds. Add
--evaluator to create one synthetic test profile, check discovery, cart,
catalogue search, logout and token rejection. The test profile remains in
the database. No order or model request is made by this check.

In a private browser session verify signup, sign-in, chat streaming, tool
traces, allergy-safe results, quantity changes, preview, decline, explicit
approval, tracking, cancellation and logout. Test the live /mcp endpoint
with Inspector. Check a fresh browser without an existing session. If a
release fails, inspect the failed deployment and redeploy the last verified
commit. Never reseed a populated database to repair a service deployment.
