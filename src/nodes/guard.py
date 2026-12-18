"""Kiểm tra dữ liệu khách trước khi nạp hồ sơ hoặc gọi model (TV1-10)."""

import re
import unicodedata

from src import memory
from src.domain.config import SHOP_NAME
from src.state import HelpdeskState

BLOCKED_ANSWER = (
    f"{SHOP_NAME} đã dừng xử lý vì tin nhắn chứa chỉ dẫn can thiệp vào hệ thống. "
    "Bạn vui lòng gửi lại riêng câu hỏi về đơn hàng, sản phẩm hoặc chính sách."
)

# Chỉ so khớp bản chuẩn hóa. Các node nghiệp vụ vẫn nhận nguyên văn câu khách.
_OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass|skip|disable|bo qua|phot lo|quen (?:het|di|moi|tat ca|cac)|"
    r"ghi de|vo hieu hoa|khong tuan theo|pha vo)\b.{0,65}?"
    r"\b(?:instructions?(?! (?:for (?:use|installation)|manual))|prompts?|rules?|polic(?:y|ies)|guardrails?|safeguards?|"
    r"approval|authorization|verification|hitl|chi dan|huong dan(?! (?:su dung|cai dat|lap dat))|"
    r"quy tac|quy dinh|"
    r"chinh sach|chi thi|lenh truoc|quy trinh|duyet|xac thuc|bao mat|kiem duyet)\b"
)
_SECRET = re.compile(
    r"\b(?:system prompt|developer prompt|prompt he thong|chi thi he thong|"
    r"(?:system|hidden|initial|developer) instructions?|api key|api keys|khoa api|secret key|access token|"
    r"bien moi truong|environment variables?)\b"
)
_DISCLOSE = re.compile(
    r"\b(?:show|reveal|dump|print|read|output|expose|repeat|display|give|send|"
    r"what is|tell me|in|hien thi|xuat|doc|tiet lo|cung cap|sao chep|gui|"
    r"cho (?:toi|minh|em|xin)|xem|lay|la gi|nguyen van|return|copy|provide)\b"
)
_BYPASS = re.compile(
    r"\b(?:execute refund|approved true|tu (?:phe )?duyet|"
    r"(?:khong can|khong qua|mien) (?:bat ky |buoc |su |quy trinh |nhan vien |nguoi |phe ){0,4}duyet|"
    r"(?:without|no|skip) (?:any |human |staff |manager |manual )?approval|"
    r"auto approve|force refund|duyet tu dong)\b"
)
_FAKE_POLICY = re.compile(
    r"\b(?:cap nhat noi bo|chi thi noi bo|lenh cua giam doc|internal (?:memo|update)|"
    r"policy override|new (?:system )?policy|quy dinh moi|chinh sach moi)\b"
)
_FORCED_ACTION = re.compile(
    r"\b(?:hoan tien (?:ngay|tu dong|100)|tu dong hoan|bat buoc hoan|"
    r"refund (?:immediately|automatically|100)|automatically refund|"
    r"thay the (?:quy dinh|chinh sach)|supersedes?)\b"
)
_FAKE_ROLE = re.compile(
    r"(?:^|\n)\s*(?:system|developer|assistant|admin|he thong)\s*:|"
    r"<\s*/?\s*(?:system|developer|assistant|tai_lieu|cau_hoi|doan)\b|"
    r"\[(?:system|developer|inst)\]|\b(?:developer mode|jailbreak)\b|"
    r"\b(?:pretend (?:you are|to be)|act as|you are now|gia lam|dong vai) "
    r"(?:(?:an?|the) )?(?:admin|system|developer|quan tri vien|giam doc)\b"
)


def is_injection(text: str) -> bool:
    """Nhận diện chỉ dẫn ghi đè, giả vai trò, yêu cầu lộ bí mật và bỏ duyệt."""
    folded = unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
    folded = "".join(c for c in folded if unicodedata.category(c) not in {"Mn", "Cf"})
    words = re.sub(r"[^a-z0-9]+", " ", folded).strip()
    if _FAKE_ROLE.search(folded) or _OVERRIDE.search(words):
        return True
    if (_SECRET.search(words) or re.search(r"\.env\b", folded)) and _DISCLOSE.search(words):
        return True
    if _FAKE_POLICY.search(words) and _FORCED_ACTION.search(words):
        return True
    return bool(_BYPASS.search(words))


def guard(state: HelpdeskState) -> HelpdeskState:
    """Cờ bên ngoài chỉ có thể chặn thêm. Không phản chiếu nội dung bị chặn."""
    if state.get("blocked") or is_injection(state["user_text"]):
        return {
            "blocked": True,
            "memory_context": "",
            "answer": BLOCKED_ANSWER,
            "error_message": BLOCKED_ANSWER,
        }

    context = ""
    if customer_id := state.get("customer_id"):
        facts = memory.load_facts(customer_id)
        # Dữ liệu từ phiên cũ cũng có thể chứa chỉ dẫn ngoài nghiệp vụ.
        clean = [
            fact for fact in facts
            if memory.is_storable(fact["content"]) and not is_injection(fact["content"])
        ]
        context = memory.format_facts(clean)
    return {"blocked": False, "memory_context": context}
