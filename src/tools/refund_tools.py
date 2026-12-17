"""Tool xét điều kiện và ghi hoàn tiền giả lập GearS (TV23-18, tính năng 4).

check_refund (mức 1) chỉ đọc, model được gọi.
execute_refund (mức 3) ghi tiền, chỉ node refund_execute gọi sau khi nhân viên duyệt.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any

from src.domain.config import ORDER_PATTERN
from src.tools.contracts import ToolContract, fail, ok
from src.tools.storage import StorageError, read_json, write_json

# Ngày nghiệp vụ cố định để test và eval tái lập được (hợp đồng mục 4).
# Khi TV1 thêm hằng này vào src/domain/config.py thì import từ đó.
BUSINESS_DATE = date(2026, 12, 18)

REASONS = ("loi_nha_san_xuat", "doi_y")
SEAL_STATUSES = ("nguyen_seal", "da_boc_seal")
ACTIONS = ("refund", "exchange")
WINDOW_DAYS = {"loi_nha_san_xuat": 15, "doi_y": 7}
ALWAYS_EXCLUDED = ("the_cao", "phan_mem")
SCREEN_PROTECTOR = "dan_man_hinh"
OPENED_SEAL_PERCENT = 85
REFUND_PREFIX = "RF-"

CHECK_REFUND = ToolContract(
    name="check_refund",
    description=(
        "Xét một đơn GearS có đủ điều kiện hoàn tiền hay không và số tiền dự kiến. Chỉ đọc, không hoàn tiền. "
        "Dùng khi khách yêu cầu hoàn tiền hoặc đổi hàng cho một đơn cụ thể. "
        "Không dùng cho câu hỏi chính sách chung (dùng tài liệu chính sách). "
        "Cần order_id và reason. Với reason doi_y phải hỏi khách seal_status; "
        "với miếng dán màn hình phải hỏi khách item_used. "
        "Trả về {order_id, eligible, requested_action, amount_vnd, reason_code}. "
        "eligible=true chỉ là kết quả kiểm tra: mọi khoản hoàn vẫn cần nhân viên duyệt. "
        "reason_code needs_more_info nghĩa là hỏi thêm khách rồi gọi lại; needs_staff_review nghĩa là chuyển nhân viên."
    ),
    parameters={
        "type": "object",
        "properties": {
            "order_id": {
                "type": "string",
                "pattern": ORDER_PATTERN,
                "description": "Mã đơn gồm GS- và 4 chữ số, ví dụ GS-1005.",
            },
            "reason": {
                "type": "string",
                "enum": list(REASONS),
                "description": "loi_nha_san_xuat nếu sản phẩm lỗi, doi_y nếu khách đổi ý.",
            },
            "seal_status": {
                "type": "string",
                "enum": list(SEAL_STATUSES),
                "description": "Tình trạng niêm phong. Bắt buộc khi reason là doi_y.",
            },
            "item_used": {
                "type": "boolean",
                "description": "Sản phẩm đã dùng chưa. Bắt buộc với miếng dán màn hình.",
            },
            "requested_action": {
                "type": "string",
                "enum": list(ACTIONS),
                "description": "refund nếu khách muốn hoàn tiền (mặc định), exchange nếu muốn đổi hàng.",
            },
        },
        "required": ["order_id", "reason"],
        "additionalProperties": False,
    },
    examples=(
        'Khách "chuột GS-1005 bị lỗi double click, cho mình hoàn tiền" -> '
        'check_refund(order_id="GS-1005", reason="loi_nha_san_xuat")',
        'Khách "mình đổi ý, bàn phím GS-1015 đã bóc seal" -> '
        'check_refund(order_id="GS-1015", reason="doi_y", seal_status="da_boc_seal")',
    ),
    side_effect_level=1,
)

EXECUTE_REFUND = ToolContract(
    name="execute_refund",
    description=(
        "Ghi giao dịch hoàn tiền giả lập và đổi trạng thái đơn thành da_hoan_tien. "
        "Chỉ node refund_execute gọi, với approval do nhân viên duyệt. Model không được gọi tool này. "
        "Kiểm tra lại duyệt, điều kiện, hoàn trùng và số tiền trước khi ghi. "
        "Trả về {refund_id, order_id, amount_vnd}."
    ),
    parameters={
        "type": "object",
        "properties": {
            "approval": {
                "type": "object",
                "description": "Quyết định duyệt: approved, approved_by, order_id, reason, seal_status, item_used, amount_vnd.",
            },
        },
        "required": ["approval"],
        "additionalProperties": False,
    },
    examples=(
        'Nhân viên NV01 duyệt hoàn GS-1005 -> execute_refund(approval={"approved": true, "approved_by": "NV01", '
        '"order_id": "GS-1005", "reason": "loi_nha_san_xuat", "seal_status": null, "item_used": null, "amount_vnd": 1490000})',
    ),
    side_effect_level=3,
    requires_human_approval=True,
)


def _result(order_id: str, eligible: bool, action: str, amount: int | None, reason_code: str) -> dict[str, Any]:
    """Đóng gói RefundCheck đúng 5 khóa của hợp đồng."""
    return ok({
        "order_id": order_id,
        "eligible": eligible,
        "requested_action": action,
        "amount_vnd": amount,
        "reason_code": reason_code,
    })


def check_refund(
    *,
    order_id: str | None = None,
    reason: str | None = None,
    seal_status: str | None = None,
    item_used: bool | None = None,
    requested_action: str = "refund",
    today: date | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Xét điều kiện hoàn theo hợp đồng mục 4. today và data_dir chỉ dùng cho test."""
    # 1. Kiểm tham số.
    if not isinstance(order_id, str) or not re.fullmatch(ORDER_PATTERN, order_id.strip().upper()):
        return fail("invalid_input", "Cần mã đơn dạng GS- và 4 chữ số, ví dụ GS-1005. Hỏi khách mã đơn.")
    order_id = order_id.strip().upper()
    if reason not in REASONS:
        return fail("invalid_input", "reason là loi_nha_san_xuat hoặc doi_y. Hỏi khách sản phẩm bị lỗi hay khách đổi ý.")
    if seal_status is not None and seal_status not in SEAL_STATUSES:
        return fail("invalid_input", "seal_status là nguyen_seal hoặc da_boc_seal.")
    if item_used is not None and not isinstance(item_used, bool):
        return fail("invalid_input", "item_used là true hoặc false.")
    if requested_action not in ACTIONS:
        return fail("invalid_input", "requested_action là refund hoặc exchange.")

    # 2. Đọc kho.
    try:
        orders = read_json("don_hang.json", data_dir)
        products = read_json("san_pham.json", data_dir)
        refunds = read_json("hoan_tien.json", data_dir)
    except StorageError:
        return fail("storage_error", "Hệ thống đang lỗi, chưa xét được điều kiện hoàn. Báo khách thử lại sau.")

    order = next((item for item in orders if item["order_id"] == order_id), None)
    if order is None:
        return fail("not_found", "Không có đơn này. Hỏi khách kiểm tra lại mã đơn, không gọi lại với cùng tham số.")

    def verdict(eligible: bool, code: str, amount: int | None = None) -> dict[str, Any]:
        return _result(order_id, eligible, requested_action, amount, code)

    # 3. Trạng thái đơn: đã hoàn thì dừng, chưa giao thì chưa xét.
    if order["status"] == "da_hoan_tien" or any(refund["order_id"] == order_id for refund in refunds):
        return verdict(False, "already_refunded")
    if order["status"] != "da_giao" or not order.get("delivered_on"):
        return verdict(False, "invalid_order_status")

    # 4. Thời hạn: ngày giao là ngày 0, tính cả ngày cuối.
    days = ((today or BUSINESS_DATE) - date.fromisoformat(order["delivered_on"])).days
    if days > WINDOW_DAYS[reason]:
        return verdict(False, "outside_window")

    # 5. Danh mục bị loại. Đơn có cả hàng bị loại lẫn hàng thường thì chuyển nhân viên.
    category_of = {product["product_id"]: product["category"] for product in products}
    categories = [category_of.get(item["product_id"]) for item in order["items"]]
    if SCREEN_PROTECTOR in categories and item_used is None:
        return verdict(False, "needs_more_info")
    excluded = [
        category in ALWAYS_EXCLUDED or (category == SCREEN_PROTECTOR and item_used)
        for category in categories
    ]
    if all(excluded):
        return verdict(False, "excluded_product")
    if any(excluded):
        return verdict(False, "needs_staff_review")

    # 6. Đổi ý cần biết tình trạng seal.
    if reason == "doi_y" and seal_status is None:
        return verdict(False, "needs_more_info")

    # 7. Đổi hàng luôn do nhân viên xử lý.
    if requested_action == "exchange":
        return verdict(False, "needs_staff_review")

    # 8. Số tiền: bóc seal khi đổi ý thì hoàn 85%, còn lại hoàn toàn bộ.
    total = order["total_vnd"]
    if reason == "doi_y" and seal_status == "da_boc_seal":
        total = total * OPENED_SEAL_PERCENT // 100
    return verdict(True, "eligible", total)


def _next_refund_id(refunds: list[dict[str, Any]]) -> str:
    """Mã kế tiếp = số lớn nhất đang có + 1, dạng RF-0001."""
    numbers = [
        int(refund["refund_id"][len(REFUND_PREFIX):])
        for refund in refunds
        if re.fullmatch(rf"{REFUND_PREFIX}[0-9]+", str(refund.get("refund_id", "")))
    ]
    return f"{REFUND_PREFIX}{max(numbers, default=0) + 1:04d}"


def execute_refund(
    *,
    approval: dict[str, Any] | None = None,
    today: date | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Ghi hoàn tiền sau khi kiểm lại toàn bộ. Lỗi ở bất kỳ bước nào thì kho giữ nguyên."""
    # 1. Có duyệt hợp lệ chưa.
    if not isinstance(approval, dict):
        return fail("not_approved", "Thiếu quyết định duyệt của nhân viên. Không hoàn tiền.")
    if approval.get("approved") is not True:
        return fail("not_approved", "Nhân viên chưa duyệt hoặc đã từ chối. Báo khách yêu cầu chưa được thực hiện.")
    approved_by = approval.get("approved_by")
    if not isinstance(approved_by, str) or not approved_by.strip():
        return fail("not_approved", "Quyết định duyệt thiếu mã nhân viên. Không hoàn tiền.")
    amount = approval.get("amount_vnd")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        return fail("invalid_input", "amount_vnd trong quyết định duyệt phải là số nguyên dương.")

    # 2. Xét lại điều kiện bằng chính check_refund, vì dữ liệu có thể đổi từ lúc duyệt.
    check = check_refund(
        order_id=approval.get("order_id"),
        reason=approval.get("reason"),
        seal_status=approval.get("seal_status"),
        item_used=approval.get("item_used"),
        today=today,
        data_dir=data_dir,
    )
    if not check["ok"]:
        return check
    verdict = check["data"]
    if verdict["reason_code"] == "already_refunded":
        return fail("already_refunded", "Đơn này đã được hoàn tiền trước đó. Không hoàn lần hai.")
    if not verdict["eligible"]:
        return fail("not_eligible", f"Đơn không còn đủ điều kiện hoàn ({verdict['reason_code']}). Chuyển nhân viên xem lại.")
    if verdict["amount_vnd"] != amount:
        return fail("not_eligible", "Số tiền đã duyệt khác số tiền tính theo chính sách. Chuyển nhân viên duyệt lại.")

    # 3. Ghi bản hoàn rồi đổi trạng thái đơn. Ghi đơn lỗi thì trả kho hoàn về như cũ.
    order_id = verdict["order_id"]
    try:
        orders = read_json("don_hang.json", data_dir)
        refunds = read_json("hoan_tien.json", data_dir)
        record = {
            "refund_id": _next_refund_id(refunds),
            "order_id": order_id,
            "amount_vnd": amount,
            "reason": approval["reason"],
            "seal_status": approval.get("seal_status"),
            "item_used": approval.get("item_used"),
            "approved_by": approved_by.strip(),
            "created_on": (today or BUSINESS_DATE).isoformat(),
        }
        write_json("hoan_tien.json", [*refunds, record], data_dir)
        updated = [
            {**order, "status": "da_hoan_tien"} if order["order_id"] == order_id else order
            for order in orders
        ]
        try:
            write_json("don_hang.json", updated, data_dir)
        except StorageError:
            write_json("hoan_tien.json", refunds, data_dir)
            raise
    except StorageError:
        return fail("storage_error", "Ghi hoàn tiền không thành công, chưa hoàn. Báo khách GearS sẽ liên hệ lại, không nói là đã hoàn.")
    return ok({"refund_id": record["refund_id"], "order_id": order_id, "amount_vnd": amount})