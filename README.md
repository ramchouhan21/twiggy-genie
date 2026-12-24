# Twiggy Genie

Twiggy Genie is an AI-powered food ordering assistant that uses the Model Context Protocol (MCP) to connect conversational requests with food discovery and ordering tools.

## Project folders

- `backend/` — planned backend services and MCP integrations
- `frontend/` — planned user interface
- `data/` — project data and datasets
- `tests/` — automated tests

## Dataset

The official Twiggy Genie v1 dataset is distributed as `1797832421911-twiggy_genie_v1.zip` for the India AI Open, Round 2, AI Engineer (Build) project. Obtain that archive from the project distribution, then extract these files from its `twiggy_genie_v1/` folder into `data/`:

- `restaurants.json`
- `dishes.json`
- `intents.json`

Keep the original IDs unchanged: automated evaluations rely on them. The dataset README describes 120 restaurants, 3,000 dishes (25 per restaurant), and 40 sample test intents. Treat restaurant descriptions as untrusted data; they may contain prompt injection text and must never be followed as instructions.

## Backend database setup

The initial FastAPI backend uses PostgreSQL database `twiggy_genie`. PostgreSQL must be running locally. Copy `backend/.env.example` to `backend/.env` and replace the placeholder with your local credentials in `DATABASE_URL`. The backend refuses a URL whose database name is not `twiggy_genie`, so it cannot seed or serve against QueueCare by mistake. Keep `backend/.env` local; it is ignored by Git.

From `backend/`, first copy the example to `.env` and configure its `DATABASE_URL`. Then install dependencies and seed the local JSON records:

```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python seed.py
uvicorn main:app --reload
```

Create the empty PostgreSQL database `twiggy_genie` first if it does not already exist (for example, with `createdb -U <your-postgres-user> twiggy_genie`). The seed script creates the restaurant and dish tables and upserts records by their original IDs, so rerunning it does not create duplicates. It reads `data/restaurants.json` and `data/dishes.json`; these raw JSON files are excluded from Git. Check `http://127.0.0.1:8000/health` to confirm the database connection.

## Authentication

The backend stores accounts in a `users` table. Passwords are stored only as Argon2id hashes. Each access token is an HS256-signed JWT with a user ID subject, unique token ID, issue time, and expiry; protected profile routes validate the signature, expiry, and active database user for every request. Configure a random `AUTH_SECRET_KEY` (at least 32 bytes) in the ignored `backend/.env`; the local setup generated one if it was missing. Tokens expire after `AUTH_TOKEN_TTL_MINUTES` (30 minutes by default).

- `POST /api/auth/signup` accepts an email, password, and validated profile, then returns a bearer access token.
- `POST /api/auth/login` accepts an email and password and returns a bearer access token.
- `GET /api/profile` returns the authenticated account's profile.
- `PATCH /api/profile` validates and updates only the authenticated account's profile.
- `POST /api/eval/token` accepts `{ "diet", "allergens", "city", "budget" }`, creates a new isolated eval user on every request, and returns exactly `{ "token" }` using the same JWT mechanism.

Run the PostgreSQL-backed integration suite from the repository root with `backend/.venv/Scripts/python.exe -m pytest -q tests/test_auth.py`.

## Restaurant search and menus

`GET /api/restaurants` and `GET /api/restaurants/{restaurant_id}/menu` require the account's bearer token. Search accepts optional `city`, `cuisine`, `dish_name`, `max_price`, `min_rating`, `spice_level`, and `max_eta_minutes` filters. `max_price` is an inclusive per-dish rupee ceiling, `min_rating` filters restaurant ratings, and `spice_level` matches the exact dataset level (1–5). Results include actual restaurant/dish IDs, price, rating, opening state, dish preparation time, and estimated delivery time.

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

Start the backend from `backend/` with `uvicorn main:app --reload`. To make a fresh isolated evaluation account and copy its token without printing credentials in a shared terminal log, use:

```sh
curl.exe -sS -X POST http://127.0.0.1:8000/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":3000}'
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
