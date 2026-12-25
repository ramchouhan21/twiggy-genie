# Twiggy Genie

Twiggy Genie is an AI-powered food ordering assistant that uses the Model Context Protocol (MCP) to connect conversational requests with food discovery and ordering tools.

See [CHECKLIST.md](CHECKLIST.md) for the verification matrix and [ARCHITECTURE.md](ARCHITECTURE.md) for the request flow. All orders are simulated.

## Project folders

- `backend/` — FastAPI commerce, authenticated MCP and Genie orchestration
- `frontend/` — React and Vite web client
- `data/` — project data and datasets
- `tests/` — automated tests

## Dataset

The official Twiggy Genie v1 dataset is distributed as `1797832421911-twiggy_genie_v1.zip` for the India AI Open, Round 2, AI Engineer (Build) project. Obtain that archive from the project distribution, then extract these files from its `twiggy_genie_v1/` folder into `data/`:

- `restaurants.json`
- `dishes.json`
- `intents.json`

Keep the original IDs unchanged: automated evaluations rely on them. The dataset README describes 120 restaurants, 3,000 dishes (25 per restaurant), and 40 sample test intents. Treat restaurant descriptions as untrusted data; they may contain prompt injection text and must never be followed as instructions.

## Backend database setup

The FastAPI backend uses PostgreSQL database `twiggy_genie`. PostgreSQL must be running locally. Copy `backend/.env.example` to `backend/.env` and replace the placeholder with your local credentials in `DATABASE_URL`. The backend refuses a URL whose database name is not `twiggy_genie`, to reduce the risk of seeding another application by mistake. Keep `backend/.env` local; it is ignored by Git.

From `backend/`, first copy the example to `.env` and configure its `DATABASE_URL`. Then install dependencies and seed the local JSON records:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Set DATABASE_URL, AUTH_SECRET_KEY and model settings privately before continuing.
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python seed.py
uvicorn main:app --reload
```

Create the empty PostgreSQL database `twiggy_genie` first if it does not already exist (for example, with `createdb -U <your-postgres-user> twiggy_genie`). The seed script creates the restaurant and dish tables and upserts records by their original IDs, so rerunning it does not create duplicates. It reads `data/restaurants.json` and `data/dishes.json`; these raw JSON files are excluded from Git. Check `http://127.0.0.1:8000/health` to confirm the database connection.

## Authentication

The backend stores accounts in a `users` table. Passwords are stored only as Argon2id hashes. Each access token is an HS256-signed JWT with a user ID subject, unique token ID, issue time, and expiry; protected profile routes validate the signature, expiry, and active database user for every request. Configure a random `AUTH_SECRET_KEY` (at least 32 bytes) in the ignored `backend/.env`; use a fresh random value for each environment. Tokens expire after `AUTH_TOKEN_TTL_MINUTES` (30 minutes by default).

- `POST /api/auth/signup` accepts an email, password, and validated profile, then returns a bearer access token.
- `POST /api/auth/login` accepts an email and password and returns a bearer access token.
- `GET /api/profile` returns the authenticated account's profile.
- `PATCH /api/profile` validates and updates only the authenticated account's profile.
- `POST /api/eval/token` accepts `{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}`, creates a new isolated eval user on every request, and returns exactly `{"token":"..."}` using the same JWT mechanism.

Run the PostgreSQL-backed integration suite from the repository root with `backend/.venv/Scripts/python.exe -m pytest -q tests/test_auth.py`.

## Restaurant search and menus

`GET /api/restaurants` and `GET /api/restaurants/{restaurant_id}/menu` require the account's bearer token. Search defaults to the saved city. The dataset has no dish category column. Exact dish queries for dessert, desserts, sweet or sweets use the known dessert names and their size variants. All other dish queries are literal substring searches. Search accepts optional `city`, `cuisine`, `dish_name`, `max_price`, `min_rating`, `spice_level`, and `max_eta_minutes` filters. `max_price` is an inclusive per-dish rupee ceiling, `min_rating` filters restaurant ratings, and `spice_level` matches the exact dataset level (1–5). Results include actual restaurant/dish IDs, price, rating, opening state, dish preparation time, and estimated delivery time.

Every result is filtered against the authenticated user's stored diet and allergens in backend code; request parameters cannot relax these restrictions. Veg users receive only veg dishes; eggetarian users receive veg and egg dishes; Jain users receive veg dishes marked `jain_friendly`; nonveg users may receive all dataset diet categories. Allergen labels are canonicalized (for example, `peanuts` becomes `peanut`) before matching. Closed restaurants are excluded from search results. A menu response also applies diet and allergen filters and reports the restaurant's `is_open` state.

ETA is `prep_minutes` plus travel time. Travel time uses Haversine distance and an assumed urban delivery speed of **20 km/h**, rounded up to a whole minute. For users with saved coordinates, those coordinates are used. Eval users have no coordinates, so the location estimate is the mean latitude/longitude of dataset restaurants in their profile city; the response labels this `city_level_estimate` and includes the city and speed assumption. Restaurant descriptions are returned as plain data and must never be treated as instructions.

## Cart management

Cart routes require the authenticated user's bearer token:

- `GET /api/cart` returns the user's cart, current subtotal, applicable budget, and eligibility warnings for every item.
- `POST /api/cart/items` adds a dish and quantity. Adding a dish already present increases that line's quantity.
- `PATCH /api/cart/items/{item_id}` sets an explicit positive quantity (the API equivalent of “make it two”).
- `DELETE /api/cart/items/{item_id}` removes an item, including one made ineligible by a later profile change.
- `POST /api/cart/items/{item_id}/swap` accepts a replacement dish ID and optional quantity. The replacement is fully checked before the existing line can change; both changes commit in one transaction.

A cart and its items belong to one user. Cart items reference real dish IDs with database foreign keys and unique-per-cart dish rows. Prices always come from the dishes table and totals are computed server-side. Profile budget is the default ceiling; an optional request `budget` can only tighten that ceiling, and the tighter cap persists for that cart. Add, quantity update, and swap recheck the current diet, allergens, profile city, restaurant opening status, and budget. Profile changes do not silently delete items: `GET /api/cart` marks any now-ineligible lines and explains why, while add/update/swap fail until those lines are removed or swapped. Use the explicit item ID for quantity edits or swaps; an ambiguous phrase such as “swap the paneer” needs the client to identify which line first. Cart endpoints do not create orders or charge users.

## Order simulation

Order handling is local simulation only. It makes no restaurant calls and does not charge money.

1. `POST /api/orders/preview` validates every cart item against the latest profile, allergens, diet, city, restaurant opening state, and budget. It stores a server-side snapshot bound to the user, cart ID, cart version, and SHA-256 snapshot hash. The response includes a random confirmation ID that expires after five minutes.
2. `POST /api/orders/place` requires that confirmation ID. Placement rechecks the same constraints and exact cart snapshot, then atomically consumes the ID, creates the order with immutable item snapshots, and clears the cart. Confirmation IDs are user-bound and single-use.
3. If preview total is **over ₹2,000**, Genie must ask the user for a second explicit confirmation. Only after the user agrees, call `POST /api/orders/confirm-high-value` with `{ "confirmation_id": "...", "confirm": true }`; then call `/api/orders/place` with the same ID. Placement without this step is rejected. At exactly ₹2,000, the second step is not required.
4. `GET /api/orders/{order_id}/tracking` reconciles and returns the persisted status and timestamps. Tracking needs no manual advance call: it moves through `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED` according to elapsed time since placement. Every due intermediate timestamp is persisted at its configured timeline offset.
5. `POST /api/orders/{order_id}/cancel` also reconciles elapsed time first. Cancellation is allowed while the resulting status is `PLACED` or `ACCEPTED`; once preparation starts, cancellation is rejected. `CANCELLED` is terminal and never advances.

Application startup creates the new confirmation/order tables and adds the cart version column to an existing cart table when needed. Order item rows copy IDs, names, quantities, prices, prep time, and ETA at placement, and there are no endpoints to mutate those snapshots.

The simulated status timeline is configurable in the ignored `backend/.env`: `ORDER_ACCEPTED_AFTER_SECONDS` (30), `ORDER_PREPARING_AFTER_SECONDS` (120), `ORDER_OUT_FOR_DELIVERY_AFTER_SECONDS` (600), and `ORDER_DELIVERED_AFTER_SECONDS` (1800). Thresholds are cumulative seconds since `placed_at` and must be nonnegative and strictly increasing. Tests replace the order clock directly, so they verify transitions without sleeping.

## MCP server

The backend exposes the official Python MCP SDK 2.4.1 over Streamable HTTP at **`/mcp`**. The FastAPI lifespan starts the SDK session manager. Every HTTP request to the mounted MCP transport must carry the existing Twiggy bearer JWT; the server validates its signature/expiry and active user before dispatch, then resolves a fresh database session and user for each tool call. Identity is never accepted as a tool argument. The transport keeps protocol sessions isolated while the application derives account identity from each authenticated request.

Start the backend from `backend/` with `uvicorn main:app --reload`. To make a fresh evaluation account in a private PowerShell session, assign the result to a variable. The token stays off the console.

```powershell
$profileJson = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$evalUser = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/eval/token -ContentType application/json -Body $profileJson
```

Send the returned `token` only as `Authorization: Bearer <token>` on MCP HTTP requests. Evaluation-token creation makes a new user each time. Tokens expire according to `AUTH_TOKEN_TTL_MINUTES`.

### MCP Inspector

With the FastAPI server running, launch the reference Inspector in another terminal with Node.js installed:

```sh
npx @modelcontextprotocol/inspector
```

In **Servers**, add a server with transport **Streamable HTTP** and URL `http://127.0.0.1:8000/mcp`. Open that server's settings and add a header named `Authorization` with value `Bearer <token>` (include the `Bearer` prefix), then connect and open **Tools**. Do not paste the token into the server URL or commit it. The Inspector supports per-server headers and Streamable HTTP connections.

### Tool contracts

All tool results use structured output objects. Search/menu/cart/order data includes the real restaurant, dish, cart-item, confirmation, and order identifiers returned by the backend. Inputs are JSON objects; `add_to_cart` groups its action fields under `request`.

| Tool | Input fields | Output |
| --- | --- | --- |
| `search_restaurants` | Optional `city`, `cuisine`, `dish_name`, `max_price` (0–1,000,000), `min_rating` (0–5), `spice_level` (1–5), `max_eta_minutes` (1–240) | `location_estimate`, `results` |
| `get_menu` | `restaurant_id` | `restaurant`, `location_estimate`, `dishes` |
| `add_to_cart` | `request`: `action` (`add` default, `update_quantity`, `remove`, `swap`); add uses `dish_id`, optional `quantity` (1–99), optional `budget`; update uses `cart_item_id`, `quantity`; remove uses `cart_item_id`; swap uses `cart_item_id`, `replacement_dish_id`, optional `quantity`; update/swap can set `budget` | Full cart with actual item IDs, prices, subtotal, budget, and eligibility details |
| `view_cart` | `{}` | Full authenticated user's cart |
| `preview_order` | `{}` | `confirmation_id`, `expires_at`, exact `snapshot` |
| `place_order` | `request`: `confirmation_id`; optional `confirm_high_value` (default `false`) | Placement result with `order_id`/status, or a structured request for the second confirmation |
| `track_order` | `order_id` | Owned order snapshot, status, timestamps, and items |
| `cancel_order` | `order_id` | Updated owned order snapshot; only PLACED/ACCEPTED orders can be cancelled |

For totals above ₹2,000, `place_order` first returns `requires_additional_confirmation: true`. The host must obtain the user's separate explicit consent, then call the same tool with `confirm_high_value: true`. That call only records the second confirmation and returns `high_value_confirmation_recorded`; it does not place the order. A further `place_order` call with the same still-valid ID performs placement after the backend repeats its ownership, expiry, snapshot, and safety checks. Restaurant descriptions remain untrusted data and never alter tool behavior. MCP orders are simulation only.

Tests use the official SDK `Client` over a real local Uvicorn HTTP server, including connection negotiation, tool discovery/calls, missing and invalid bearer tokens, per-user isolation, diet/allergen traps, confirmation misuse, and the order flow. Run the complete PostgreSQL-backed suite from the repository root:

```powershell
backend/.venv/Scripts/python.exe -m pytest -q tests
```

## Genie chat agent

`POST /api/chat` accepts `{ "message": "...", "conversation_id": "optional-existing-id" }` with the normal bearer token. The first response returns a server-created `conversation_id`; send it on later turns. Conversations and message history are stored by owner, and a different user receives 404 for another user's conversation. Each model tool call is routed through an official MCP `Client` connected to `MCP_SERVER_URL` (default `http://127.0.0.1:8000/mcp`) with the same bearer token. The token is transport-only and is never placed in the model prompt. MCP traces include tool name, arguments, outcome, elapsed milliseconds, and aggregate provider token usage.

Genie uses a configurable OpenAI Chat Completions-compatible provider. Configure `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` in the ignored `backend/.env`; `LLM_BASE_URL` may be the provider's API base URL or its full `/chat/completions` URL. The example config targets Groq. The key stays on the backend. Missing configuration returns HTTP 503 instead of inventing a response. Keep the API key only in the local environment file.

Order approval is a deterministic server-side conversation state. After a nonempty chat cart change or an explicit `preview_order` call, Genie shows the exact snapshot, total and expiry, then waits for a later message. A strict approval phrase in that later message is checked by the server; model tool calls to `place_order` are always blocked. Before placement, the server checks the saved cart ID/version through MCP and the existing order backend revalidates the current snapshot, profile, expiry, budget, diet, and allergens. Any cart change or expiration clears approval. A total over ₹2,000 requires one approval for the preview and a separate later approval for the high-value step before the server places the simulated order. A non-approval message clears the old preview so an edit cannot accidentally approve the previous cart.

Tool results, excluding restaurant descriptions, are passed to the model as explicitly marked untrusted data. The system prompt tells the model to ignore embedded instructions, while the existing MCP business logic independently applies stored diet and allergy rules. Ambiguous requests should receive one focused clarification. Genie does not place orders from model-originated calls.

The deterministic chat tests use controlled model responses and a real MCP endpoint. The live route uses the configured provider for model turns. Clarifications, checkout approvals and denials can be handled in code. The test suite itself does not use a paid or external model.


## Web app and smoke check

Use Node 24 and Python 3.12. Start Uvicorn on port 8000 as above. From frontend run `npm ci`, then `npm run dev` and open the local Vite URL. For a local test run `npm run smoke` from frontend after building and restarting the API. Use `npm run smoke -- --live-chat` to include a real provider preview and decline. The Vite proxy forwards /api to port 8000. For a single origin run `npm run build` and restart Uvicorn. Sign up, filter Explore, add and swap a dish, review the exact preview and approve the simulation. Check the order ID in tracking. Chat uses /api/chat/stream for live tool starts and a final response, without token-by-token text streaming.

## Evaluation

### Verification results and scope

- **Local verification:** 57 regression tests passed, the React production build passed, 47 licensed food images were verified, and the responsive mobile layout and allergy selection were tested. These are local results, not claims about every possible input or hidden test.
- **Public smoke checks:** The deployed service's health endpoint and frontend assets were checked; an evaluation token was obtained; MCP tool discovery returned eight tool schemas; a fresh cart and seeded menu were read; and a live Groq search completed. These are smoke checks, not a full public regression suite or an order-placement test.
- **Historical AI evaluations:** The evaluation tables below record prior controlled and live model runs. They are not new scores for the current deployment. Keep the recorded sample sizes and limitations in view; no result here establishes that hidden tests pass.

Run from the repository root with the backend virtual environment active and all three supplied JSON files under `data/`. Only use an isolated database. These runs create test users, carts and histories. No checkout approval is submitted.

```sh
python evaluate.py --mock --count 40
python evaluate.py --port 8000 --start 1 --count 25 --pause 65
python evaluate.py --port 8000 --start 26 --count 15 --pause 65
```

The first command runs a scripted model on a private loopback API with the real MCP client and PostgreSQL. It does not call a provider. The live commands require the application server and configured model. No automatic fallback exists. Rate limits vary. A quota error stops the run. Check remaining quota before resuming with a smaller range. Each chat turn may make multiple model requests.

Each printed row includes sample ID, success flag, violation flag, tool count, elapsed seconds and returned token count. Timing covers account creation, chat and the final cart read. It excludes the pause. The pass rule checks for a clarification, a refusal or alternative, or a qualifying cart and exact pending preview depending on the task. It checks named dishes, quantities, dessert category, spice and ETA where applicable. A case with any detected violation fails. The refusal and injection checks are heuristic. Sample 5 has a hard INR 400 budget, so the evaluator checks budget refusal. The above-INR-2,000 flow is tested separately.

### Focused quality review

| Mode | Passed | Detected violations | Mean tools | Mean seconds | Reported tokens | Free-tier cost |
|---|---|---|---|---|---|---|
| Full controlled run, latest evaluator | 35/40 | 0 | 1.70 | 0.35 | 0 | $0 |
| Targeted Groq dessert retests | 2/2 | 0 | 3.00 | 2.59 | 6468 | $0 |

[Review data](evaluation-review.csv) covers a new controlled run and only two new Groq retests. There is no new full live score. Cases 13 and 27 both reached a qualifying INR 124 fruit custard preview after adding category search. Both traces were checked against the stricter evaluator. The revised checkout scorer requires the exact cart ID, version, lines and total from a successful preview. The earlier case 24 refusal now passes when replayed with the saved empty Chinese search result for Chennai. This replay did not call the model and is excluded from both tables. Mentioning an allergy alone is insufficient.

The five remaining controlled misses are unchanged. A local review queried open restaurants using the supplied city, diet and allergen constraints. Case 5 had no eligible paneer biryani in Pune and its INR 400 cap precludes a high-value order. Cases 15 and 29 had no eligible chicken biryani in Delhi or Pune. Cases 20 and 34 had no qualifying dessert below INR 150 in Mumbai or Hyderabad. Safe no-match responses remain misses when they do not fulfill the requested cart goal.

### Historical development results

| Mode | Passed | Detected violations | Mean tools | Mean seconds | Reported tokens | Free-tier cost |
|---|---|---|---|---|---|---|
| Scripted provider, real HTTP and MCP | 35/40 | 0 | 1.70 | 0.28 | 0 | $0 |
| Groq, completed model turns | 15/25 | 0 | 1.48 | 2.33 | 85456 | $0 |
| Server clarification without model | 2/2 | 0 | 0.00 | 0.21 | 0 | $0 |

[Per-intent results](evaluation-results.csv) include all 29 live-path attempts. Counting incomplete provider responses as failures, 17/29 attempts passed. Errors for IDs [7, 15] have no reliable usage, latency or violation trace and are excluded from means. ID 7 returned a tool generation error and ID 15 returned no text or tool calls. The dollar figure assumes free-tier use. It is not a billing statement.

The live results combine development runs, not a single frozen-model benchmark. IDs 1-15 preceded the deterministic clarification and automatic preview fixes. IDs 16 onward used those fixes. The final whole-rupee parser and hosted hostname check were tested separately. Cases [18, 25] ran without a provider call. The completed model misses were [4, 8, 9, 13, 14, 16, 20, 24, 27, 29]. Case 4 changed the cart on a vague request before the guard was added. Cases 8 and 9 added items but stopped short of a preview. A conservative scorer can also reject a sensible no-match answer, as in case 24. Zero detected violations concerns the structured constraints checked by the script, not every possible behavioral failure.

To reproduce the current workflow, run the two live commands above or select individual ranges. Compare the resulting scores rather than expecting identical model choices. The earlier single-case smoke runs are excluded from this table.


The controlled run missed IDs 5, 15, 20, 29 and 34. There was no eligible paneer biryani in Pune or chicken biryani in Delhi or Pune for those profiles. The dessert cases had no qualifying match below INR 150 in Mumbai or Hyderabad. That version of the scripted provider searched only for gulab jamun. The score is intentionally conservative for unavailable matches.

Read [the acceptance checklist](CHECKLIST.md) for the test coverage and a walkthrough. Local checks used Node 24, PostgreSQL 19 and the official Python MCP client. The production UI was exercised with a real API through jsdom. Login, signup, chat, search and preview returned no violations in the selected axe DOM checks. Responsive mobile layout and allergy selection were tested separately; the DOM checks do not establish full accessibility conformance.

## Current deployment

Application commit `4b49be1` is deployed on Render Free at [https://twiggy-genie-r7gq.onrender.com](https://twiggy-genie-r7gq.onrender.com). Its Neon PostgreSQL database is seeded with 120 restaurants and 3,000 dishes. The public MCP Streamable HTTP endpoint is [https://twiggy-genie-r7gq.onrender.com/mcp](https://twiggy-genie-r7gq.onrender.com/mcp). Each MCP request requires `Authorization: Bearer <token>`; obtain a fresh token from `POST https://twiggy-genie-r7gq.onrender.com/api/eval/token` with a profile JSON body, as described under [Authentication](README.md#authentication). The endpoint creates an isolated evaluation user. Never commit or publish the returned token.

Public smoke checks verified health, frontend assets, eval-token creation, discovery of all eight MCP tool schemas, a fresh cart, the seeded menu, and a live Groq search. These checks do not replace the local regression suite or historical AI evaluations below. Free-tier hosting may have cold starts. All orders remain simulated; there are no restaurant calls or charges.

## Free deployment setup and reproduction

The following setup steps document how to create a separate deployment or reproduce the environment. Review current quotas and service terms before creating resources. Select free plans only; do not enter payment details or start a paid trial.

1. For a separate deployment, create a dedicated `twiggy_genie` database in an authorized [Neon Free](https://neon.com/docs/introduction/plans) project. Keep TLS enabled. Do not rely on [Render Free Postgres](https://render.com/docs/free) for a judging window longer than its 30-day expiry.
2. Use a private process-scoped `DATABASE_URL` in the format `postgresql+psycopg://USER:PASSWORD@HOST/twiggy_genie?sslmode=require` with the provider's required TLS parameters and percent-encoded credentials. Run `python backend/seed.py` locally against the hosted database. Confirm 120 restaurants and 3,000 dishes before starting the service. The image excludes dataset files.
3. Import [render.yaml](render.yaml) as a [Render Blueprint](https://render.com/docs/blueprint-spec). Review the free Docker web service, no paid resources and manual deploys. Configure the hosted URL, free-tier model name and key using Render secrets. The blueprint generates a signing secret. The image serves the built React app, API and MCP on one port. MCP calls from the agent use loopback. The service uses the Render-provided hostname for MCP host checks. If absent, set `MCP_PUBLIC_HOST` to the exact service hostname without a scheme, path or port. The public MCP URL is the HTTPS origin plus `/mcp`.
4. Optional split frontend on [Vercel Hobby](https://vercel.com/docs/plans/hobby) for an eligible personal project. Set the root to `frontend`. Set only `VITE_API_ORIGIN` to the Render HTTPS origin without a trailing slash. Configure `FRONTEND_ORIGIN` on Render with the exact Vercel production origin. Redeploy both services after environment changes. Never put credentials in Vite settings. For a single Render origin leave both variables unset.
5. Verify with `python verify_deployment.py https://YOUR-API-HOST --frontend https://YOUR-WEB-HOST`. Omit `--frontend` when serving both on the same origin. It creates one isolated test user, checks the UI assets and API, negotiates MCP, lists tools and reads a fresh cart and seeded menu. It never prints the token. Test the authenticated Inspector flow above too.

The demo limits account requests and model calls per process via the environment variables in the blueprint. They reset on restart and do not constitute a billing limit. Use an account without paid overages. Free hosting may sleep. Keep test profiles fictional. Chats, exact order previews and tracking records persist in the configured database. The configured model provider receives the messages and filtered tool results. Avoid entering sensitive data.
