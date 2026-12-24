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
