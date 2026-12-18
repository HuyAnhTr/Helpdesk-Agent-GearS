"""Bộ đăng ký tool tập trung của GearS (TV23-21).

Node của TV1 chỉ dùng module này: lấy danh mục schema đưa cho LLM và gọi tool theo tên.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from src.tools import mcp_client
from src.tools.contracts import ToolContract, fail
from src.tools.order_tools import LOOKUP_ORDER, lookup_order
from src.tools.refund_tools import CHECK_REFUND, EXECUTE_REFUND, check_refund, execute_refund
from src.tools.stock_tools import CHECK_STOCK, check_stock
from src.tools.ticket_tools import CREATE_TICKET, create_ticket

from dataclasses import dataclass
from typing import Any, Callable

from src.tools.contracts import ToolContract, fail
from src.tools.order_tools import LOOKUP_ORDER, lookup_order
from src.tools.refund_tools import CHECK_REFUND, EXECUTE_REFUND, check_refund, execute_refund
from src.tools.stock_tools import CHECK_STOCK, check_stock
from src.tools.ticket_tools import CREATE_TICKET, create_ticket


@dataclass(frozen=True)
class RegisteredTool:
    """Một tool gồm khai báo (contract) và hàm thực thi."""

    contract: ToolContract
    handler: Callable[..., dict[str, Any]]


REGISTRY: dict[str, RegisteredTool] = {
    tool.contract.name: tool
    for tool in (
        RegisteredTool(LOOKUP_ORDER, lookup_order),
        RegisteredTool(CHECK_STOCK, check_stock),
        RegisteredTool(CREATE_TICKET, create_ticket),
        RegisteredTool(CHECK_REFUND, check_refund),
        RegisteredTool(EXECUTE_REFUND, execute_refund),
    )
}


def model_tools() -> list[RegisteredTool]:
    """Các tool model được gọi: bỏ mọi tool cần nhân viên duyệt (execute_refund)."""
    return [tool for tool in REGISTRY.values() if not tool.contract.requires_human_approval]


def model_tool_schemas() -> list[dict[str, Any]]:
    """Danh mục JSON Schema truyền vào tham số tools khi gọi LLM."""
    return [tool.contract.to_llm_schema() for tool in model_tools()]


def side_effect_level(name: str) -> int | None:
    """Mức tác dụng phụ để ghi trace. None nếu tên không có trong registry."""
    tool = REGISTRY.get(name)
    return tool.contract.side_effect_level if tool else None


def call_tool(name: str, arguments: Any, *, internal: bool = False) -> dict[str, Any]:
    """Gọi tool theo tên với tham số model đề xuất.

    internal=True chỉ dành cho node refund_execute của TV1, để gọi tool cần duyệt.
    """
    tool = REGISTRY.get(name)
    if tool is None:
        return fail("invalid_input", f"Không có tool tên {name!r}. Chỉ dùng tool trong danh mục được cung cấp.")
    if tool.contract.requires_human_approval and not internal:
        return fail("not_approved", "Tool này cần nhân viên duyệt và không được gọi trực tiếp. Dùng check_refund rồi chờ duyệt.")

    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return fail("invalid_input", "Tham số tool phải là một object JSON.")

    # Chỉ nhận đúng các tham số đã khai báo. Nhờ vậy model không truyền được
    # tham số nội bộ như data_dir hay today, dù hàm Python có nhận chúng.
    allowed = set(tool.contract.parameters.get("properties", {}))
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        return fail("invalid_input", f"Tham số không hợp lệ: {', '.join(unknown)}. Chỉ dùng: {', '.join(sorted(allowed))}.")
    missing = [key for key in tool.contract.parameters.get("required", []) if key not in arguments]
    if missing:
        return fail("invalid_input", f"Thiếu tham số bắt buộc: {', '.join(missing)}.")

    # NC #9: khi bật GEARS_USE_MCP=1, tool đọc đi qua MCP Server thay vì gọi hàm trực tiếp.
    if mcp_client.routes(name):
        return mcp_client.call_tool(name, arguments)
    return tool.handler(**arguments)