"""Trạng thái dùng chung giữa các node của StateGraph."""

from operator import add
from typing import Annotated, Literal, TypedDict

from langgraph.channels import UntrackedValue

from src.rag.retriever import RetrievedChunk


FallbackReason = Literal[
    "blocked", "out_of_scope", "schema_error", "step_budget", "tool_loop",
    "service_error", "tool_denied", "staff_review", "policy_review",
]


class RefundProposal(TypedDict):
    """Thông tin cố định từ bước kiểm tra, trước khi nhân viên quyết định."""

    order_id: str
    reason: Literal["loi_nha_san_xuat", "doi_y"]
    seal_status: Literal["nguyen_seal", "da_boc_seal"] | None
    item_used: bool | None
    amount_vnd: int


class RefundApproval(RefundProposal):
    """Quyết định do node duyệt tạo từ phản hồi của nhân viên."""

    approved: bool
    approved_by: str


class TurnInput(TypedDict, total=False):
    """Đầu vào mỗi lượt. Dùng một thread cho một phiên của cùng khách."""

    run_id: str
    session_id: str
    user_text: str
    customer_id: str | None
    # Cờ chặn chỉ áp dụng cho lượt hiện tại, kể cả khi caller đặt sẵn.
    blocked: Annotated[bool, UntrackedValue(bool)]


class HelpdeskState(TurnInput, total=False):
    """Mỗi node trả về các trường do nó cập nhật.

    Graph tăng turn khi bắt đầu lượt, giữ nguyên khi resume từ interrupt.
    Caller có thể cấp run_id mới, mặc định graph tự tạo. Guard kiểm tra lại đầu vào ở từng lượt.
    """

    turn: int
    memory_context: str
    retrieved_chunks: list[RetrievedChunk]
    citation_ok: bool | None

    messages: Annotated[list[dict], add]
    audit_events: Annotated[list[dict], add]
    turn_audit_start: int
    turn_started_ns: int
    audit_trace: dict | None
    last_run_id: str

    intent: str | None
    order_id: str | None
    phone: str | None
    schema_error: bool
    fallback_reason: FallbackReason | None
    needs_handoff: bool
    steps_left: int
    turn_message_start: int
    tool_signatures: list[str]
    ticket_id: str | None

    verified_order_id: str | None
    refund_proposal: RefundProposal | None
    refund_id: str | None
    approval: RefundApproval | None
    approved: bool | None

    answer: str
    error_message: str | None
