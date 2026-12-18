"""Test MCP Server và adapter gọi tool qua MCP (TV23-28/29, NC #9). Không gọi LLM.

Phần lớn test chạy server ngay trong tiến trình test, để dùng kho dữ liệu tạm.
Một test chạy mcp_server.py thật qua stdio, chỉ đọc dữ liệu.
Chạy: python -m pytest tests/test_mcp.py -q
"""

import asyncio
import json
import shutil
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("mcp")

import mcp_server  # noqa: E402
from mcp import Client  # noqa: E402

from src import memory  # noqa: E402
from src.graph import build_graph  # noqa: E402
from src.nodes import classify, tool_agent  # noqa: E402
from src.tools import mcp_client, registry, storage  # noqa: E402
from src.tools.order_tools import lookup_order  # noqa: E402
from src.tools.stock_tools import check_stock  # noqa: E402


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    copy = tmp_path / "data"
    shutil.copytree(storage.DATA_DIR, copy)
    monkeypatch.setattr(storage, "DATA_DIR", copy)
    return copy


@pytest.fixture
def in_process(monkeypatch, sandbox):
    """Bật cờ MCP nhưng chạy server trong tiến trình test. Trả spy của mcp_client.call_tool."""
    monkeypatch.setenv(mcp_client.MCP_ENV, "1")
    monkeypatch.setattr(mcp_client, "server_params", lambda: mcp_server.server)
    spy = Mock(wraps=mcp_client.call_tool)
    monkeypatch.setattr(mcp_client, "call_tool", spy)
    return spy


def test_server_exposes_only_read_tools() -> None:
    async def names():
        async with Client(mcp_server.server) as client:
            return sorted(tool.name for tool in (await client.list_tools()).tools)

    assert asyncio.run(names()) == ["check_stock", "lookup_order"]
    assert {registry.side_effect_level(name) for name in mcp_client.MCP_TOOLS} == {1}


@pytest.mark.parametrize("name, arguments, direct", [
    ("lookup_order", {"order_id": "GS-1001"}, lookup_order),
    ("lookup_order", {"phone": "0900000999"}, lookup_order),
    ("check_stock", {"keyword": "chuột"}, check_stock),
    ("check_stock", {}, check_stock),
])
def test_mcp_result_equals_direct_call(sandbox, name, arguments, direct) -> None:
    assert mcp_client.call_tool(name, arguments, server=mcp_server.server) == direct(**arguments)


def test_registry_calls_python_directly_when_flag_off(monkeypatch, sandbox) -> None:
    monkeypatch.delenv(mcp_client.MCP_ENV, raising=False)
    spy = Mock(wraps=mcp_client.call_tool)
    monkeypatch.setattr(mcp_client, "call_tool", spy)
    assert registry.call_tool("lookup_order", {"order_id": "GS-1001"})["ok"] is True
    spy.assert_not_called()


def test_registry_routes_read_tools_through_mcp_when_flag_on(in_process) -> None:
    assert registry.call_tool("lookup_order", {"order_id": "GS-1001"}) == lookup_order(order_id="GS-1001")
    in_process.assert_called_once_with("lookup_order", {"order_id": "GS-1001"})


def test_write_tools_and_bad_arguments_never_reach_mcp(in_process) -> None:
    assert not any(mcp_client.routes(name) for name in ("create_ticket", "check_refund", "execute_refund"))
    assert registry.call_tool("lookup_order", {"data_dir": "/etc"})["error"] == "invalid_input"
    assert registry.call_tool("execute_refund", {})["error"] == "not_approved"
    in_process.assert_not_called()


def test_server_failure_returns_storage_error(monkeypatch) -> None:
    monkeypatch.setattr(mcp_client, "SERVER_SCRIPT", mcp_client.PROJECT_ROOT / "khong_co_server.py")
    result = mcp_client.call_tool("lookup_order", {"order_id": "GS-1001"})
    assert result["ok"] is False and result["error"] == "storage_error" and "GEARS_USE_MCP" in result["hint"]
    broken = SimpleNamespace(is_error=False, content=[SimpleNamespace(text="không phải JSON")])
    assert mcp_client._parse(broken)["error"] == "storage_error"


def test_stdio_server_end_to_end() -> None:
    """Chạy mcp_server.py thật trong tiến trình con, giống lúc agent bật GEARS_USE_MCP=1."""
    assert mcp_client.call_tool("lookup_order", {"order_id": "GS-1001"}) == lookup_order(order_id="GS-1001")


def test_graph_order_lookup_goes_through_mcp(monkeypatch, in_process) -> None:
    monkeypatch.setattr(classify, "structured", Mock(return_value='{"intent":"tra_don","order_id":"GS-1001","phone":null}'))
    request = {"id": "call01", "type": "function",
               "function": {"name": "lookup_order", "arguments": json.dumps({"order_id": "GS-1001"})}}
    monkeypatch.setattr(tool_agent, "chat_with_tools", Mock(side_effect=[
        {"role": "assistant", "content": None, "tool_calls": [request]},
        {"role": "assistant", "content": "Đơn GS-1001 đang chờ xác nhận."},
    ]))
    monkeypatch.setattr(memory, "structured", Mock(return_value='{"facts":[]}'))
    result = build_graph().invoke(
        {"user_text": "Đơn GS-1001 của mình tới đâu rồi?", "customer_id": "KH01"},
        {"configurable": {"thread_id": "mcp01"}},
    )
    assert result["answer"] == "Đơn GS-1001 đang chờ xác nhận."
    (event,) = result["audit_trace"]["tool_calls"]
    assert event["tool"] == "lookup_order" and event["ok"] is True
    in_process.assert_called_once_with("lookup_order", {"order_id": "GS-1001"})