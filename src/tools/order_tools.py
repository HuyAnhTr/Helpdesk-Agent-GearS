"""Tool tra cứu đơn hàng GearS (TV23-14, tính năng 2)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from src.domain.config import ORDER_PATTERN
from src.tools.contracts import ToolContract, fail, ok
from src.tools.storage import StorageError, read_json

PHONE_PATTERN = r"^0[0-9]{9}$"

LOOKUP_ORDER = ToolContract(
    name="lookup_order",
    description=(
        "Tra trạng thái và chi tiết đơn hàng GearS theo mã đơn hoặc số điện thoại đặt hàng. "
        "Dùng khi khách hỏi đơn đang ở đâu, đã giao chưa, gồm những sản phẩm nào. "
        "Không dùng để kiểm tra tồn kho (dùng check_stock) hay xét điều kiện hoàn tiền (dùng check_refund). "
        "Cần ít nhất một trong hai tham số; nếu có cả hai, đơn phải khớp cả mã đơn lẫn số điện thoại. "
        "Trả về {orders: [...]} sắp theo mã đơn; mỗi đơn có items, total_vnd, status, ordered_on, delivered_on."
    ),
    parameters={
        "type": "object",
        "properties": {
            "order_id": {
                "type": "string",
                "pattern": ORDER_PATTERN,
                "description": "Mã đơn gồm GS- và 4 chữ số, ví dụ GS-1005.",
            },
            "phone": {
                "type": "string",
                "pattern": PHONE_PATTERN,
                "description": "Số điện thoại đặt hàng, 10 chữ số, bắt đầu bằng 0.",
            },
        },
        "additionalProperties": False,
    },
    examples=(
        'Khách hỏi "đơn GS-1005 của mình tới đâu rồi?" -> lookup_order(order_id="GS-1005")',
        'Khách hỏi "số 0900000001 có đơn nào đang giao không?" -> lookup_order(phone="0900000001")',
    ),
    side_effect_level=1,
)


def _clean(value: Any) -> str | None:
    """Coi None và chuỗi rỗng là 'không cung cấp'. Giá trị không phải chuỗi giữ nguyên để báo lỗi."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def lookup_order(
    *,
    order_id: str | None = None,
    phone: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Tra đơn theo mã đơn, số điện thoại hoặc cả hai. data_dir chỉ dùng cho test."""
    order_id, phone = _clean(order_id), _clean(phone)
    if order_id is None and phone is None:
        return fail("invalid_input", "Bạn cung cấp mã đơn hoặc số điện thoại đặt hàng để GearS tra cứu nhé.")

    if order_id is not None:
        if not isinstance(order_id, str):
            return fail("invalid_input", "order_id phải là chuỗi dạng GS- và 4 chữ số, ví dụ GS-1005.")
        order_id = order_id.strip().upper()
        if not re.fullmatch(ORDER_PATTERN, order_id):
            return fail("invalid_input", "Mã đơn có dạng GS- và 4 chữ số, ví dụ GS-1005. Hỏi lại khách mã đơn đúng.")

    if phone is not None:
        if not isinstance(phone, str):
            return fail("invalid_input", "phone phải là chuỗi 10 chữ số, bắt đầu bằng 0.")
        phone = re.sub(r"[\s.\-]", "", phone)
        if not re.fullmatch(PHONE_PATTERN, phone):
            return fail("invalid_input", "Số điện thoại gồm 10 chữ số, bắt đầu bằng 0. Hỏi lại khách số đã dùng khi đặt hàng.")

    try:
        orders = read_json("don_hang.json", data_dir)
    except StorageError:
        return fail("storage_error", "Hệ thống đơn hàng đang lỗi. Báo khách thử lại sau hoặc đề nghị tạo phiếu hỗ trợ.")

    matches = [
        order
        for order in orders
        if (order_id is None or order["order_id"] == order_id)
        and (phone is None or order["phone"] == phone)
    ]
    if not matches:
        if order_id is not None and phone is not None:
            hint = "Không có đơn nào khớp cả mã đơn và số điện thoại. Nhờ khách kiểm tra lại, không gọi lại với cùng tham số."
        else:
            hint = "Không tìm thấy đơn phù hợp. Nhờ khách kiểm tra lại thông tin, không gọi lại với cùng tham số."
        return fail("not_found", hint)

    matches.sort(key=lambda order: order["order_id"])
    return ok({"orders": matches})