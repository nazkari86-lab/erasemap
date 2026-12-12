from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path
from typing import TextIO

import pytest

from erasemap import workspace_mcp
from erasemap.workspace import LocalErasureWorkspace


def test_workspace_mcp_requires_chat_extra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing_sdk(name: str) -> None:
        assert name == "mcp.server.fastmcp"
        raise ModuleNotFoundError("No module named 'mcp'", name="mcp")

    monkeypatch.setattr(workspace_mcp, "import_module", missing_sdk)
    with pytest.raises(ValueError, match=r"pip install 'erasemap\[chat\]'"):
        workspace_mcp.serve(tmp_path / "workspace.sqlite3")


def test_workspace_mcp_stdio_requires_separate_approval(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import CallToolResult

    db_path = tmp_path / "workspace.sqlite3"
    workspace = LocalErasureWorkspace.initialize(db_path)
    private_payload = "private-data-that-must-not-appear-in-tool-results"
    untrusted_argument = "untrusted-argument-that-must-not-be-echoed"
    workspace.put("subject-1", "record-1", private_payload)
    workspace.put("retained-1", "record-1", private_payload)
    workspace.snapshot()
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "erasemap.cli", "workspace", "--db", str(db_path), "serve"],
        env={"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    )

    def assert_safe(result: CallToolResult) -> None:
        response = result.model_dump_json()
        assert private_payload not in response
        assert untrusted_argument not in response
        assert str(db_path) not in response

    async def exercise_client(stderr: TextIO) -> None:
        async with (
            asyncio.timeout(20),
            stdio_client(parameters, errlog=stderr) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            expected = {
                "inspect_subject": "subject_id",
                "prepare_deletion": "subject_id",
                "deletion_status": "plan_id",
                "execute_deletion": "plan_id",
                "verify_deletion": "plan_id",
            }
            assert tools.keys() == expected.keys()
            for name, parameter in expected.items():
                tool = tools[name]
                assert tool.inputSchema["required"] == [parameter]
                assert tool.inputSchema["properties"][parameter]["type"] == "string"
                assert tool.annotations is not None
                assert tool.annotations.openWorldHint is False
                assert tool.annotations.destructiveHint is (name == "execute_deletion")
                assert tool.annotations.readOnlyHint is (
                    name not in {"prepare_deletion", "execute_deletion"}
                )
            assert (await session.list_resources()).resources == []
            assert (await session.list_prompts()).prompts == []

            async def call(name: str, **arguments: str) -> dict[str, object]:
                result = await session.call_tool(name, arguments)
                assert_safe(result)
                assert not result.isError, result.content
                assert result.structuredContent is not None
                return result.structuredContent

            read_before = await call("inspect_subject", subject_id="subject-1")
            assert read_before["counts"] == {"records": 1, "projection": 1, "managed_snapshot": 1}
            for name, arguments in (
                (untrusted_argument, {}),
                ("inspect_subject", {"subject_id": [untrusted_argument]}),
                ("inspect_subject", {"subject_id": "subject-1", "db_path": untrusted_argument}),
            ):
                rejected = await session.call_tool(name, arguments)
                assert rejected.isError
                assert_safe(rejected)

            plan = await call("prepare_deletion", subject_id="subject-1")
            assert plan["state"] == "pending"
            plan_id = plan["plan_id"]
            plan_digest = plan["plan_digest"]
            assert isinstance(plan_id, str)
            assert isinstance(plan_digest, str)
            assert (await call("verify_deletion", plan_id=plan_id))["verdict"] == "UNVERIFIED"
            denied = await session.call_tool("execute_deletion", {"plan_id": plan_id})
            assert denied.isError
            assert_safe(denied)
            assert "approv" in denied.model_dump_json().lower()
            assert workspace.inspect("subject-1")["counts"] == read_before["counts"]

            workspace.approve(plan_id, plan_digest)
            assert (await call("deletion_status", plan_id=plan_id))["state"] == "approved"
            assert (await call("execute_deletion", plan_id=plan_id))["state"] == "executed"
            verification = await call("verify_deletion", plan_id=plan_id)
            assert verification["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
            assert verification["counts"] == {"records": 0, "projection": 0, "managed_snapshot": 0}
            proof_digest = verification["proof_digest"]
            assert isinstance(proof_digest, str)
            assert re.fullmatch(r"sha256:[0-9a-f]{64}", proof_digest)
            assert (await call("inspect_subject", subject_id="retained-1"))["counts"] == (
                read_before["counts"]
            )

    with (tmp_path / "mcp-stderr.log").open("w+", encoding="utf-8") as stderr:
        asyncio.run(exercise_client(stderr))
        stderr.seek(0)
        log = stderr.read()
    assert private_payload not in log
    assert untrusted_argument not in log
