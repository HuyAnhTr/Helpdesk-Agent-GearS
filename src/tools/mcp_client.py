"""Gọi tool đọc qua MCP Server thay vì import hàm trực tiếp (TV23-29, NC #9).

Bật bằng biến môi trường GEARS_USE_MCP=1. Mặc định tắt: registry gọi hàm Python như cũ,
nên máy chưa cài gói mcp vẫn chạy được toàn bộ agent.
Mỗi lần gọi mở một tiến trình mcp_server.py qua stdio, gọi một tool rồi đóng lại.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any

from src.tools.contracts import fail
from src.tools.storage import PROJECT_ROOT

MCP_ENV = "GEARS_USE_MCP"
MCP_TOOLS = frozenset({"lookup_order", "check_stock"})
SERVER_SCRIPT = PROJECT_ROOT / "mcp_server.py"
TIMEOUT_SECONDS = 20.0
UNAVAILABLE_HINT = "Chưa kết nối được máy chủ MCP của GearS. Thử lại sau hoặc tắt GEARS_USE_MCP để tra trực tiếp."


def mcp_enabled() -> bool:
    return os.environ.get(MCP_ENV, "").strip() == "1"


def routes(name: str) -> bool:
    """True khi tool này phải đi qua MCP thay vì gọi hàm Python."""
    return mcp_enabled() and name in MCP_TOOLS


def server_params() -> Any:
    """Lệnh khởi động server: cùng trình thông dịch Python và thư mục gốc dự án."""
    from mcp import StdioServerParameters

    return StdioServerParameters(command=sys.executable, args=[str(SERVER_SCRIPT)], cwd=str(PROJECT_ROOT))


async def _call(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    from mcp import Client

    async with Client(server, read_timeout_seconds=TIMEOUT_SECONDS) as client:
        return await client.call_tool(name, arguments)


def _parse(result: Any) -> dict[str, Any]:
    """Server trả phản hồi {ok, ...} dạng JSON trong phần text đầu tiên."""
    if getattr(result, "is_error", False) or not getattr(result, "content", None):
        return fail("storage_error", UNAVAILABLE_HINT)
    try:
        payload = json.loads(result.content[0].text)
    except (AttributeError, TypeError, ValueError):
        return fail("storage_error", UNAVAILABLE_HINT)
    if not isinstance(payload, dict) or not isinstance(payload.get("ok"), bool):
        return fail("storage_error", UNAVAILABLE_HINT)
    return payload


def call_tool(name: str, arguments: dict[str, Any], *, server: Any = None) -> dict[str, Any]:
    """Gọi một tool đọc qua MCP. server=None thì chạy mcp_server.py, test có thể truyền server trong tiến trình."""
    if name not in MCP_TOOLS:
        return fail("invalid_input", f"Tool {name!r} không được mở qua MCP.")
    try:
        result = asyncio.run(_call(server if server is not None else server_params(), name, arguments))
    except Exception:
        # Không đưa chi tiết lỗi kết nối vào phản hồi cho model.
        return fail("storage_error", UNAVAILABLE_HINT)
    return _parse(result)


if __name__ == "__main__":
    # Chạy thử qua MCP thật: python -m src.tools.mcp_client GS-1001
    print(json.dumps(call_tool("lookup_order", {"order_id": sys.argv[1]}), ensure_ascii=False, indent=2))