import json
from pathlib import Path

import yaml  # type: ignore[import-untyped]
from fastapi import FastAPI
from httpx import AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from studyhub_core.config import Settings

ROOT = Path(__file__).resolve().parents[1]


async def test_studyhub_plugin(
    test_app: FastAPI, client: AsyncClient, test_settings: Settings
) -> None:
    marketplace = json.loads((ROOT / ".agents/plugins/marketplace.json").read_text())
    entry = next(item for item in marketplace["plugins"] if item["name"] == "studyhub")
    plugin = ROOT / entry["source"]["path"]
    manifest = json.loads((plugin / "plugin.json").read_text())
    assert manifest["name"] == entry["name"]

    servers = json.loads((plugin / "mcp.json").read_text())["mcpServers"]
    server = servers["studyhub"]
    assert server["type"] == "streamable-http"
    assert server["url"] == "http://127.0.0.1:8080/mcp"
    skills = {path.parent.name: path for path in (plugin / "skills").glob("*/SKILL.md")}
    assert skills.keys() == {
        "homework-assistant",
        "exam-preparation",
        "lecture-analysis",
        "study-planner",
    }
    for name, path in skills.items():
        metadata = yaml.safe_load(path.read_text().split("---", 2)[1])
        assert metadata["name"] == name
        config = yaml.safe_load((path.parent / "agents/openai.yaml").read_text())
        (dependency,) = config["dependencies"]["tools"]
        assert dependency["type"] == "mcp"
        assert servers[dependency["value"]]["url"] == dependency["url"] == server["url"]

    # Exercise the bundled URL against the test ASGI app, without using a running StudyHub.
    test_settings.local_no_auth = True
    async with (
        test_app.router.lifespan_context(test_app),
        streamable_http_client(server["url"], http_client=client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        assert (await session.initialize()).serverInfo.name == "StudyHub"
        subjects = await session.call_tool("list_subjects")
        assert not subjects.isError
        assert subjects.structuredContent == {"result": []}
