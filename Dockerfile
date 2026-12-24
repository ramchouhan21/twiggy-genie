FROM node:24-slim AS ui
WORKDIR /ui
COPY frontend/ ./
RUN npm ci && npm run build

FROM python:3.12-slim
WORKDIR /app/backend
RUN apt-get update && apt-get install -y --no-install-recommends libpq5
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/*.py ./
COPY --from=ui /ui/dist /app/frontend/dist
ENV PORT=8000
CMD ["sh","-c","export MCP_SERVER_URL=http://127.0.0.1:${PORT}/mcp && exec uvicorn main:app --host 0.0.0.0 --port ${PORT}"]
