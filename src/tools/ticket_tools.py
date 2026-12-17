"""Tool tạo phiếu hỗ trợ GearS (TV23-17, tính năng 2)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from src.domain.config import ORDER_PATTERN
from src.tools.contracts import ToolContract, fail, ok
from src.tools.storage import StorageError, read_json, write_json

CUSTOMER_PATTERN = r"^KH[0-9]+$"
TICKET_PREFIX = "TK-"
MAX_ISSUE_CHARS = 1000

CREATE_TICKET = ToolContract(
    name="create_ticket",
    description=(
        "Tạo phiếu hỗ trợ để nhân viên GearS xử lý tiếp. Tool này GHI vào kho phiếu. "
        "Chỉ dùng khi khách yêu cầu mở phiếu hoặc khi việc cần nhân viên làm (đổi hàng, hoàn một phần đơn, sự cố tool không giải quyết được). "
        "Không dùng để tra đơn (dùng lookup_order) hay xin hoàn tiền (dùng check_refund). "
        "customer_id phải là mã khách đã xác định trong phiên, không tự đoán. "
        "Nếu có order_id, đơn phải thuộc đúng khách đó. "
        "Gọi lại với cùng nội dung sẽ trả lại mã phiếu cũ, không tạo phiếu trùng. "
        "Trả về {ticket_id}. Chỉ báo khách mã phiếu do tool trả về."
    ),
    parameters={
        "type": "object",
        "properties": {
            "customer_id": {
                "type": "string",
                "pattern": CUSTOMER_PATTERN,
                "description": "Mã khách dạng KH và chữ số, ví dụ KH01, lấy từ đơn hoặc hồ sơ trong phiên.",
            },
            "issue": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_ISSUE_CHARS,
                "description": "Tóm tắt sự cố bằng tiếng Việt, một đến ba câu, đủ để nhân viên hiểu cần làm gì.",
            },
            "order_id": {
                "type": "string",
                "pattern": ORDER_PATTERN,
                "description": "Mã đơn liên quan nếu có, ví dụ GS-1005. Bỏ trống nếu sự cố không gắn với đơn nào.",
            },
        },
        "required": ["customer_id", "issue"],
        "additionalProperties": False,
    },
    examples=(
        'Khách KH04 muốn đổi chuột GS-1005 sang màu khác -> '
        'create_ticket(customer_id="KH04", issue="Khách muốn đổi chuột sang màu khác.", order_id="GS-1005")',
        'Khách KH02 hỏi xuất hóa đơn công ty -> '
        'create_ticket(customer_id="KH02", issue="Khách cần xuất hóa đơn VAT cho công ty.")',
    ),
    side_effect_level=2,
)


def _clean(value: Any) -> Any:
    """Coi None và chuỗi rỗng là 'không cung cấp'."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def _normalize_issue(issue: str) -> str:
    """Gộp khoảng trắng thừa để so phiếu trùng không bị lệch vì dấu cách."""
    return " ".join(issue.split())


def _next_ticket_id(tickets: list[dict[str, Any]]) -> str:
    """Mã kế tiếp = số lớn nhất đang có + 1, dạng TK-0001."""
    numbers = [
        int(ticket["ticket_id"][len(TICKET_PREFIX):])
        for ticket in tickets
        if re.fullmatch(rf"{TICKET_PREFIX}[0-9]+", str(ticket.get("ticket_id", "")))
    ]
    return f"{TICKET_PREFIX}{max(numbers, default=0) + 1:04d}"


def create_ticket(
    *,
    customer_id: str | None = None,
    issue: str | None = None,
    order_id: str | None = None,
    today: date | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Tạo một phiếu hỗ trợ. today và data_dir chỉ dùng cho test, model không thấy hai tham số này."""
    customer_id, issue, order_id = _clean(customer_id), _clean(issue), _clean(order_id)

    # 1. Kiểm tham số, chưa đụng tới kho.
    if customer_id is None:
        return fail("invalid_input", "Chưa xác định được khách. Tra đơn bằng lookup_order hoặc hỏi số điện thoại để lấy mã khách.")
    if not isinstance(customer_id, str) or not re.fullmatch(CUSTOMER_PATTERN, customer_id.strip().upper()):
        return fail("invalid_input", "customer_id có dạng KH và chữ số, ví dụ KH01. Lấy mã này từ đơn hàng, không tự đoán.")
    customer_id = customer_id.strip().upper()

    if issue is None or not isinstance(issue, str):
        return fail("invalid_input", "Thiếu nội dung sự cố. Hỏi khách cần GearS hỗ trợ việc gì rồi tóm tắt vào issue.")
    issue = _normalize_issue(issue)
    if len(issue) > MAX_ISSUE_CHARS:
        return fail("invalid_input", f"Nội dung sự cố dài quá {MAX_ISSUE_CHARS} ký tự. Tóm tắt lại trong một đến ba câu.")

    if order_id is not None:
        if not isinstance(order_id, str) or not re.fullmatch(ORDER_PATTERN, order_id.strip().upper()):
            return fail("invalid_input", "Mã đơn gồm GS- và 4 chữ số, ví dụ GS-1005. Bỏ order_id nếu sự cố không gắn với đơn.")
        order_id = order_id.strip().upper()

    # 2. Đối chiếu với kho: khách phải tồn tại, đơn phải thuộc khách.
    try:
        customers = read_json("khach_hang.json", data_dir)
        orders = read_json("don_hang.json", data_dir) if order_id else []
        tickets = read_json("phieu_ho_tro.json", data_dir)
    except StorageError:
        return fail("storage_error", "Hệ thống phiếu hỗ trợ đang lỗi, chưa tạo được phiếu. Báo khách thử lại sau, không nói là đã tạo.")

    if not any(customer["customer_id"] == customer_id for customer in customers):
        return fail("not_found", "Không có khách với mã này. Tra lại bằng lookup_order theo số điện thoại, không gọi lại với cùng tham số.")

    if order_id is not None:
        order = next((item for item in orders if item["order_id"] == order_id), None)
        if order is None or order["customer_id"] != customer_id:
            return fail("not_found", "Không có đơn này trong các đơn của khách. Hỏi khách kiểm tra lại mã đơn hoặc tạo phiếu không kèm mã đơn.")

    # 3. Chống tạo trùng: cùng khách, cùng đơn, cùng nội dung thì trả mã phiếu cũ.
    for ticket in tickets:
        if (
            ticket["customer_id"] == customer_id
            and ticket["order_id"] == order_id
            and _normalize_issue(ticket["issue"]) == issue
        ):
            return ok({"ticket_id": ticket["ticket_id"]})

    # 4. Ghi phiếu mới.
    record = {
        "ticket_id": _next_ticket_id(tickets),
        "customer_id": customer_id,
        "order_id": order_id,
        "issue": issue,
        "created_on": (today or date.today()).isoformat(),
    }
    try:
        write_json("phieu_ho_tro.json", [*tickets, record], data_dir)
    except StorageError:
        return fail("storage_error", "Ghi phiếu không thành công. Báo khách thử lại sau, không nói là đã tạo phiếu.")
    return ok({"ticket_id": record["ticket_id"]})