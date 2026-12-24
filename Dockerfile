# syntax=docker/dockerfile:1

# The vibe app environment deploys one image per repo, so this one holds the server (Python, apps/agent-chat) and the
# pages it serves, built to static files (apps/agent-chat-ui). A failing test in either fails the build.

# The pages' kit comes from the private registry. The token is an optional build
# secret (--secret id=npm_token,...), read from its file as mcp-gateway's template
# does, never in a layer; without it the install says "none" (pnpm drops a registry
# line whose variable is unset) and the registry is tried anonymously.
FROM node:24-slim AS pages
RUN npm install --global pnpm@10.17.0
WORKDIR /pages
COPY apps/agent-chat-ui/package.json apps/agent-chat-ui/pnpm-lock.yaml apps/agent-chat-ui/.npmrc ./
RUN --mount=type=secret,id=npm_token,required=false \
    token="$(cat /run/secrets/npm_token 2>/dev/null || true)"; \
    NPM_AUTH_TOKEN="${token:-none}" pnpm install --frozen-lockfile
COPY apps/agent-chat-ui/ ./
RUN NPM_AUTH_TOKEN=none pnpm test && NPM_AUTH_TOKEN=none pnpm build

FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY apps/agent-chat/pyproject.toml apps/agent-chat/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/agent-chat/src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM build AS test
COPY apps/agent-chat/ ./
COPY agents /agents
COPY use_cases /use_cases
ENV AGENTS_DIR=/agents
RUN uv sync --frozen && uv run --frozen pytest -q && touch /tests-passed

FROM python:3.14-slim
COPY --from=test /tests-passed /tests-passed
COPY --from=build /app/.venv /app/.venv
COPY --from=pages /pages/dist /app/ui
COPY agents /app/agents
COPY use_cases /app/use_cases
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PORT=3000 DATA_DIR=/data UI_DIR=/app/ui \
    AGENTS_DIR=/app/agents USE_CASES_DIR=/app/use_cases
# Runs as root so it can write the /data volume, whose ownership the vibe
# environment decides.
RUN mkdir -p /data
EXPOSE 3000
CMD ["agent-chat"]
