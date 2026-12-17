from fastapi import FastAPI
from starlette.routing import Route

from app.routers import agent, auth, calendar, deadlines, files, subjects, tokens
from studyhub_mcp.server import MCPRoute, lifespan

app = FastAPI(
    lifespan=lifespan,
    title="API учебных документов и дедлайнов",
    version="1.0.0",
    description=(
        "API для загрузки материалов, просмотра результатов обработки и управления дедлайнами."
    ),
)

app.router.routes.append(Route("/mcp", MCPRoute(), methods=["POST"]))
app.include_router(auth.router)
app.include_router(tokens.router)
app.include_router(subjects.router)
app.include_router(files.router)
app.include_router(deadlines.router)
app.include_router(calendar.router)
app.include_router(agent.router)


@app.get("/health", include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok"}
