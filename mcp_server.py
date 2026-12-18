"""MCP Server của GearS: mở tool đọc đơn hàng và tồn kho qua giao thức MCP (TV23-28, NC #9).

Chỉ mở 2 tool mức 1 (chỉ đọc). Tool ghi như create_ticket và execute_refund không
có ở đây, nên client MCP nào kết nối vào cũng không ghi được dữ liệu.
Chạy độc lập: python mcp_server.py   (giao tiếp qua stdin/stdout)
"""

from __future__ import annotations

from typing import Any

from mcp.server import MCPServer

from src.domain.config import SHOP_NAME
from src.tools.order_tools import LOOKUP_ORDER
from src.tools.order_tools import lookup_order as _lookup_order
from src.tools.stock_tools import CHECK_STOCK
from src.tools.stock_tools import check_stock as _check_stock

server = MCPServer(
    name="gears-orders",
    instructions=f"Tra cứu đơn hàng và tồn kho của {SHOP_NAME}, cửa hàng hư cấu. Chỉ đọc, không ghi dữ liệu.",
)


@server.tool(name=LOOKUP_ORDER.name, description=LOOKUP_ORDER.full_description())
def lookup_order(order_id: str | None = None, phone: str | None = None) -> dict[str, Any]:
    """Gọi đúng hàm Python của tool, giữ nguyên phản hồi {ok, data} hoặc {ok, error, hint}."""
    return _lookup_order(order_id=order_id, phone=phone)


@server.tool(name=CHECK_STOCK.name, description=CHECK_STOCK.full_description())
def check_stock(product_id: str | None = None, keyword: str | None = None) -> dict[str, Any]:
    """Tham số data_dir của hàm gốc không được mở ra ngoài."""
    return _check_stock(product_id=product_id, keyword=keyword)


if __name__ == "__main__":
    server.run("stdio")