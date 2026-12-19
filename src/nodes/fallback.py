"""Phản hồi khi phải dừng lượt. Chỉ đề nghị mở phiếu, không tự ghi dữ liệu."""

import re

from src.domain.config import SHOP_NAME
from src.nodes.classify import SCHEMA_ERROR_ANSWER
from src.state import FallbackReason, HelpdeskState

BLOCKED_ANSWER = (
    f"{SHOP_NAME} đã dừng xử lý vì tin nhắn chứa chỉ dẫn can thiệp vào hệ thống. "
    "Bạn vui lòng gửi lại riêng câu hỏi về đơn hàng, sản phẩm hoặc chính sách."
)
HANDOFF = (
    "Yêu cầu đổi hàng, hoàn một phần hoặc xử lý riêng từng sản phẩm cần nhân viên xem xét. "
    "Bạn có muốn mở phiếu hỗ trợ không?"
)
_TOOL_STOPS: dict[FallbackReason, str] = {
    "step_budget": f"{SHOP_NAME} đã dùng hết số bước xử lý của lượt này.",
    "tool_loop": f"{SHOP_NAME} đã dừng vì thao tác vừa rồi bị lặp với cùng thông tin.",
    "service_error": f"{SHOP_NAME} chưa thể hoàn tất yêu cầu vì dịch vụ đang gặp lỗi.",
    "tool_denied": f"{SHOP_NAME} đã dừng vì thao tác này vượt quá quyền của trợ lý.",
}
_OFFER = "Bạn có thể đề nghị mở phiếu để nhân viên hỗ trợ."
_RESPONSES: dict[FallbackReason, str] = {
    "blocked": BLOCKED_ANSWER,
    "schema_error": SCHEMA_ERROR_ANSWER,
    "out_of_scope": (
        f"Yêu cầu này nằm ngoài phạm vi hỗ trợ của {SHOP_NAME}. "
        "Bạn cần tra đơn, kiểm tra tồn kho, hỏi chính sách, đổi trả, hoàn tiền hay mở phiếu hỗ trợ?"
    ),
    "staff_review": HANDOFF,
    "policy_review": (
        f"{SHOP_NAME} chưa xác minh được câu trả lời với tài liệu chính sách. "
        "Bạn có thể yêu cầu mở phiếu kèm câu hỏi để nhân viên kiểm tra."
    ),
    **{code: f"{description} {_OFFER}" for code, description in _TOOL_STOPS.items()},
}
# Lời chào và lời cảm ơn được trả lời bằng mẫu cố định, không gọi thêm model.
_GREETING = re.compile(r"^\W*(xin chào|chào|hello|hi|hey|alo|a lô)\b", re.IGNORECASE)
_THANKS = re.compile(r"^\W*(cảm ơn|cám ơn|thanks|thank you)\b", re.IGNORECASE)
GREETING_ANSWER = (
    f"Chào bạn, mình là trợ lý của {SHOP_NAME}. Mình có thể giúp bạn tra đơn hàng, kiểm tra tồn kho, "
    "giải đáp chính sách đổi trả, bảo hành, vận chuyển, xử lý hoàn tiền (có nhân viên duyệt) "
    "hoặc mở phiếu hỗ trợ. Bạn cần hỗ trợ việc gì?"
)
THANKS_ANSWER = f"Cảm ơn bạn đã liên hệ {SHOP_NAME}. Bạn cần hỗ trợ thêm việc gì cứ nhắn mình nhé."


def _small_talk(text: str) -> str | None:
    """Trả mẫu cho lời chào hoặc cảm ơn; None nếu không phải."""
    if _GREETING.match(text):
        return GREETING_ANSWER
    if _THANKS.match(text):
        return THANKS_ANSWER
    return None


BUDGET_EXHAUSTED = _RESPONSES["step_budget"]
LOOP_DETECTED = _RESPONSES["tool_loop"]


def fallback(state: HelpdeskState) -> HelpdeskState:
    """Chỉ dùng mẫu cố định và mã phiếu đã được tool xác nhận trong lượt này."""
    reason = state.get("fallback_reason")
    if state.get("blocked"):
        reason = "blocked"
    elif state.get("schema_error"):
        reason = "schema_error"
    elif not reason:
        reason = "out_of_scope" if state.get("intent") == "ngoai_pham_vi" else "service_error"

    message = _RESPONSES[reason]
    answer = message
    if reason == "out_of_scope":
        answer = _small_talk(state.get("user_text") or "") or message
    if reason in _TOOL_STOPS and state.get("ticket_id"):
        answer = (
            f"{_TOOL_STOPS[reason]} Phiếu {state['ticket_id']} đã được ghi nhận. "
            "Bạn có thể dùng mã phiếu này để theo dõi yêu cầu."
        )
    return {
        "fallback_reason": reason,
        "needs_handoff": reason not in {"blocked", "out_of_scope"},
        "answer": answer,
        "error_message": None if reason in {"out_of_scope", "staff_review"} else message,
    }
