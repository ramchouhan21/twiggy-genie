# Twiggy Genie

React uses same-origin /api requests by default. For a separate Vercel build the only public variable is the HTTPS API origin. The backend allows one exact web origin. The browser keeps the short-lived bearer in session storage. FastAPI resolves the user from the signed token. Evaluation users are newly created and isolated. No client-supplied user ID authorizes access.

## Agent path

POST /api/chat returns one turn. POST /api/chat/stream sends newline-delimited JSON for each tool start and the final reply. The model receives tool schemas and a bounded history. Genie uses the official authenticated MCP client over Streamable HTTP. External clients can use the same eight tools at /mcp. Both paths share PostgreSQL-backed commerce logic. A provider error ends the turn. An earlier MCP cart change can already have committed, so reload the cart before retrying.

Restaurant descriptions are untrusted. MCP omits description text, and Genie removes description fields, addresses and confirmation IDs from tool context. Preview replies are summarized before entering model history. The user sees a trace rendered as text, with confirmation IDs and recognizable bearer credentials removed. The model requests one tool at a time and should clarify ambiguous requests. Search samples are limited for context size. Filtering and mutation guards use saved diet, allergen, location and budget rules. Clarification quality and matching natural-language preferences still depend on the model.

## Decisions and limits

Genie handles explicit approval, rejection and common context-free requests directly. For other turns the provider gets at most 80 history messages, the authenticated profile constraints and tool schemas. The model receives a sample of up to six restaurants with their two least expensive matching dishes. A search miss does not prove a dish is unavailable. The tool layer checks the full dataset on every mutation.

The agent accepts sequential function calls. It converts flat cart arguments into the MCP request envelope, enforces recognized whole-rupee limits and rejects model-originated placement. A successful change to a nonempty cart triggers a server-requested preview. A change does not authorize placement. The service returns quota errors to the caller without retrying. No model is called for the later approval messages.

## Checkout

Preview snapshots capture the delivery address, line items, prices, delivery estimate, profile, cart version and total. The confirmation ID is a server lookup key. Chat refuses model-generated placement and stores pending state against the authenticated conversation. A later explicit yes triggers a fresh cart check. Above ₹2,000 a second yes is required. The order service checks ownership, expiry and the current snapshot before placement. Independent MCP clients must obtain human approval themselves. The server can verify the confirmation ID but cannot observe a human clicking a third-party control.

Simulation timestamps determine tracking state on reads. There are no payment or restaurant integrations. The browser polls the selected order every five seconds.

## Deployment boundaries

A single Uvicorn worker owns the Streamable HTTP session manager and local demo limits. Durable state lives in PostgreSQL. The SDK allows loopback by default. A public instance also admits its exact service hostname from MCP_PUBLIC_HOST or RENDER_EXTERNAL_HOSTNAME. Keep hosted secrets outside the client bundle. Use a dedicated database and seed it from a trusted local copy before deployment.

## Walkthrough

Use an isolated user. Ask for something nice, then specify a dish. Show the tool inputs, adjust quantity, swap, preview, edit the cart and try the stale approval. Show the new total and approve only the new preview. Track and cancel before preparation. Compare a failed live intent with the raw trace before changing a filter or prompt.
