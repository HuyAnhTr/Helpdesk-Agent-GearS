"""Trạng thái dùng chung giữa các node của StateGraph."""

from operator import add
from typing import Annotated, Literal, TypedDict


class RefundApproval(TypedDict):
    """Quyết định do node duyệt tạo từ phản hồi của nhân viên."""

    approved: bool
    approved_by: str
    order_id: str
    reason: Literal["loi_nha_san_xuat", "doi_y"]
    seal_status: Literal["nguyen_seal", "da_boc_seal"] | None
    item_used: bool | None
    amount_vnd: int


class HelpdeskState(TypedDict, total=False):
    """Mỗi node trả về các trường do nó cập nhật.

    Khi bắt đầu lượt mới trên cùng thread, caller cấp run_id mới và
    khởi tạo lại các trường xử lý theo lượt, kể cả quyết định duyệt.
    Khi tiếp tục từ interrupt, giữ nguyên trạng thái của lượt hiện tại.
    """

    run_id: str
    session_id: str
    user_text: str
    customer_id: str | None

    messages: Annotated[list[dict], add]
    audit_events: Annotated[list[dict], add]

    intent: str | None
    order_id: str | None
    phone: str | None
    schema_error: bool
    blocked: bool
    steps_left: int

    approval: RefundApproval | None
    approved: bool | None

    answer: str
    error_message: str | None
