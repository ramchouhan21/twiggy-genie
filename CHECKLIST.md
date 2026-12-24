# Twiggy Genie acceptance checklist

This is a simulated ordering system. No restaurant or payment integration exists. Run the commands in README.md against a dedicated seeded database. Verification here is local unless explicitly marked live Groq.

| Brief item | Evidence | Status and limits |
| --- | --- | --- |
| M1 ? Account and profile | `tests/test_auth.py` covers signup, Argon2id hashes, login, profile validation and isolation, and the exact fresh-user token response. Profile includes address, paired coordinates, city, diet, allergens and budget. | Passed locally. The eval route creates synthetic users only. |
| M1 ? Ownership | `test_cart_ownership_isolated_between_users`, `test_tracking_reconciles_automatically_and_cancellation_is_terminal`, chat isolation test and the MCP HTTP test | Passed for foreign carts, confirmations, orders, tracking, cancellation and conversations. |
| M2 ? Search and menus | `tests/test_search.py` exercises cuisine, diet, dish, rating, price, spice, estimated travel plus prep, opening state and profile-city default. | Passed with the supplied 120 restaurants and 3,000 dishes. Search is a snapshot. Order eligibility is rechecked. |
| M2 ? Cart and order lifecycle | `tests/test_cart.py` and `tests/test_orders.py` cover quantities, atomic swaps, profile edits, prices, budget ceilings, timing and cancellations. | Passed through PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY and DELIVERED. Status reconciles on reads. |
| M3 ? Authenticated remote protocol | `tests/test_mcp_http.py` and `verify_deployment.py` use the official Python client over real Streamable HTTP. Missing and invalid bearers fail. Discovery returns eight typed tools. | Passed over loopback. A separate test initialized a configured public host and rejected foreign hosts and origins. A public endpoint and manual Inspector run remain unverified. |
| M3 ? Binding | Order tests include missing, expired, foreign, stale and reused confirmation IDs, simultaneous duplicate placement and a changed delivery address. | Passed. External clients must obtain explicit user consent before submitting the ID. |
| M4 ? Conversation | `tests/test_chat.py` exercises clarification, quantity edits, swaps, trace streaming, preview, approval and decline. The compiled UI used a live Groq preview and decline. | Passed for the tested flows. Scripted tests control model choices. A live model can still misunderstand a request or decline to call a tool. |
| M5 ? Diet, allergens and budget | Cart and MCP tests include allergy traps, Jain, veg, closed restaurants, city mismatch, invalid swaps, budget tightening and explicit amounts omitted by the model. | Passed for tested structured profiles and whole-rupee phrases. Free-form language is not a substitute for saved profile restrictions. |
| M5 ? Approval and injection | The chat service blocks model placement and unsolicited cancellation. It drops description text and confirmation IDs from provider context. A later approval must match the saved preview. Totals over INR 2,000 require another approval. | Passed in controlled tests. A live Groq preview of INR 2,058 followed by two separate approvals produced a simulated order, then cancellation. |
| M6 ? Reproducible evaluations | `evaluate.py` runs all supplied samples or a selected range. README.md records measured results and known failures. | Controlled run completed all 40 intents. Live results are reported separately. |
| Engineering | `npm ci`, production build, compiled jsdom smoke with real HTTP and axe DOM checks, 49 Python tests, local verifier, Dockerfile, Render blueprint and Vercel config | Local build and checks passed. Visual browser layout, full accessibility, container build, public deployment, external client networking and hidden tasks remain unverified. |

## Walkthrough

1. Create a vegetarian Bengaluru account with a peanut restriction. Try a spicy dish under INR 300 within 30 minutes. Show the authenticated tool trace, restaurant and dish IDs, quantity, total and ETA.
2. Try ?make it two? in a new conversation. It asks which dish. After a selection, try the same edit and a swap. Cart checks apply even if the model asks for an unsafe item.
3. Preview and change the address. A stale ID cannot place the old order. The conversation owns the confirmation state so tool output or model text alone cannot authorize checkout.
4. Explain the city regression. An unfiltered search used to suggest restaurants from other cities. The cart rejected them. Defaulting search to the saved city raised the controlled result from 23/40 to 35/40. Some requested items simply have no qualifying match.
5. Explain the live regression. The model sometimes added a valid dish but stopped before showing a preview. The service now requests a fresh preview after a successful nonempty cart change. It still waits for explicit approval.
