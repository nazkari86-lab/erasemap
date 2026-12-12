"""Local MCP access to one operator-configured erasure workspace."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

from erasemap.workspace import LocalErasureWorkspace, WorkspaceError


@dataclass(frozen=True)
class _WorkspaceTool:
    operation: Callable[[str], dict[str, object]]
    parameter: str
    description: str
    read_only: bool = True
    destructive: bool = False
    idempotent: bool = True


def serve(db_path: Path) -> None:
    """Serve workspace tools over stdio until the client disconnects."""
    try:
        fastmcp = import_module("mcp.server.fastmcp")
        mcp_types = import_module("mcp.types")
    except ModuleNotFoundError as error:
        if error.name != "mcp":
            raise
        raise ValueError(
            "Install the chat extra with `python -m pip install 'erasemap[chat]'`."
        ) from error

    workspace = LocalErasureWorkspace(db_path)
    tools = {
        "inspect_subject": _WorkspaceTool(
            workspace.inspect,
            "subject_id",
            "Inspect record counts and deletion state for one subject in this local workspace.",
        ),
        "prepare_deletion": _WorkspaceTool(
            workspace.prepare,
            "subject_id",
            "Prepare a deletion plan for local review and return its ID and digest for approval.",
            read_only=False,
            idempotent=False,
        ),
        "deletion_status": _WorkspaceTool(
            workspace.plan,
            "plan_id",
            "Read a deletion plan's current state, approval status and scope.",
        ),
        "execute_deletion": _WorkspaceTool(
            workspace.execute,
            "plan_id",
            "Erase the plan's registered local data after the operator approves it in the CLI.",
            read_only=False,
            destructive=True,
        ),
        "verify_deletion": _WorkspaceTool(
            workspace.verify,
            "plan_id",
            "Verify an executed plan and return the verdict and proof for its local scope.",
        ),
    }

    def tool_error(message: str) -> object:
        return mcp_types.CallToolResult(
            content=[mcp_types.TextContent(type="text", text=message)], isError=True
        )

    # The SDK is optional. Handle inputs here to keep SDK validation errors from echoing
    # chat-supplied values or unexpected backend errors back into the conversation.
    class WorkspaceMCP(fastmcp.FastMCP):  # type: ignore[misc, name-defined]
        async def call_tool(self, name: str, arguments: dict[str, object]) -> object:
            tool = tools.get(name)
            if tool is None:
                return tool_error("Unknown workspace tool.")
            value = arguments.get(tool.parameter)
            if not isinstance(value, str) or len(arguments) != 1:
                return tool_error(f"Expected only a string {tool.parameter}.")
            try:
                result = tool.operation(value)
                return mcp_types.CallToolResult(
                    content=[mcp_types.TextContent(type="text", text=json.dumps(result))],
                    structuredContent=result,
                )
            except WorkspaceError as error:
                return tool_error(str(error))
            except Exception:
                return tool_error("The local workspace could not complete this operation.")

    server = WorkspaceMCP(
        "EraSeMap Workspace",
        instructions=(
            "Work with the configured local workspace using subject IDs and plan IDs. "
            "Plan approval is available only to the operator in a local terminal."
        ),
        # SDK warnings and protocol parsing errors can contain raw input.
        log_level="CRITICAL",
    )
    for name, tool in tools.items():
        server.add_tool(
            tool.operation,
            name=name,
            description=tool.description,
            annotations=mcp_types.ToolAnnotations(
                readOnlyHint=tool.read_only,
                destructiveHint=tool.destructive,
                idempotentHint=tool.idempotent,
                openWorldHint=False,
            ),
            structured_output=True,
        )
    server.run(transport="stdio")
