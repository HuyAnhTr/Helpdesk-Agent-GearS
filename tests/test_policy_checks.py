"""Unit test cho bộ kiểm nội dung chính sách (TV23-30) và reviewer dùng bộ kiểm thật.

Không gọi LLM: đối chiếu câu trả lời mẫu với 39 đoạn chính sách thật trong data/policies.
Chạy: python -m pytest tests/test_policy_checks.py -q
"""

import pytest

from src.nodes.reviewer import reviewer
from src.rag.loader_chunker import load_policy_chunks
from src.rag.policy_checks import check_policy_consistency, conditions, quantities

CHUNKS = {chunk["doc_id"]: chunk for chunk in load_policy_chunks()}
QUOTE = (
    "- Khách đổi ý được trả hàng trong vòng 7 ngày kể từ ngày nhận hàng nếu sản phẩm "
    "còn nguyên seal, tức niêm phong chưa bóc. [doc#3]"
)


def check(line: str, *doc_ids: str) -> dict:
    return check_policy_consistency(line, [CHUNKS[doc_id] for doc_id in doc_ids])


def test_quantities_read_money_percent_and_ranges() -> None:
    assert quantities("Đơn 1.000.000đ hoàn 85%, tiền về trong 3 đến 7 ngày") == {
        (1000000, "vnd"), (85, "%"), (3, "ngay"), (7, "ngay"),
    }
    assert quantities("Cùng tỉnh: 1–2 ngày làm việc") == {(1, "ngay"), (2, "ngay")}
    assert quantities("Nhận ngày 10/12, xem [doc#3] và 01_doi_tra.md") == set()


def test_conditions_treat_chua_boc_as_nguyen_seal() -> None:
    assert conditions("niêm phong chưa bóc seal") == {"seal": {"nguyen_seal"}}
    assert conditions("Đã bóc seal, khách đổi ý") == {"seal": {"boc_seal"}, "ly_do": {"doi_y"}}


@pytest.mark.parametrize("line, doc_id", [
    (QUOTE, "doc#3"),
    ("- Khi còn nguyên seal, có thể trả trong 7 ngày [doc#3]", "doc#3"),
    ("- Đổi ý khi đã bóc seal được hoàn 85% giá trị đơn [doc#10]", "doc#10"),
    ("- Đổi ý còn nguyên seal được hoàn 100% [doc#10]", "doc#10"),
    ("- Đơn 1.000.000đ bóc seal được hoàn 850.000đ [doc#4]", "doc#4"),
    ("- Tiền về tài khoản trong 3 đến 7 ngày làm việc [doc#12]", "doc#12"),
    ("- Lỗi nhà sản xuất được đổi trả trong 15 ngày [doc#2]", "doc#2"),
    ("- Phí giao cùng tỉnh là 20.000đ [doc#20]", "doc#20"),
    ("- Mọi khoản hoàn tiền cần nhân viên GearS duyệt [doc#9]", "doc#9"),
])
def test_supported_lines_pass(line: str, doc_id: str) -> None:
    assert check(line, doc_id) == {"ok": True, "reason": None, "detail": "Khớp với đoạn được dẫn."}


@pytest.mark.parametrize("line, doc_id, reason", [
    (QUOTE.replace("7 ngày", "30 ngày"), "doc#3", "unsupported_number"),
    ("- Đã bóc seal vẫn hoàn 100% [doc#4]", "doc#4", "unsupported_number"),
    ("- Đơn 1.000.000đ bóc seal được hoàn 900.000đ [doc#4]", "doc#4", "unsupported_number"),
    ("- Tiền về tài khoản trong 3-10 ngày làm việc [doc#12]", "doc#12", "unsupported_number"),
    ("- Đã bóc seal vẫn hoàn 100% [doc#10]", "doc#10", "condition_conflict"),
    ("- Nguyên seal thu phí 15% [doc#4]", "doc#4", "condition_conflict"),
    ("- Đổi ý được đổi trả trong 15 ngày [doc#2]", "doc#2", "condition_conflict"),
    ("- Phí giao cùng tỉnh là 50.000đ [doc#20]", "doc#20", "condition_conflict"),
    ("- Khách được tặng voucher iPhone miễn phí [doc#9]", "doc#9", "low_overlap"),
    ("- [doc#3]", "doc#3", "empty_claim"),
])
def test_contradicting_lines_fail_with_reason(line: str, doc_id: str, reason: str) -> None:
    result = check(line, doc_id)
    assert result["ok"] is False and result["reason"] == reason


def test_no_source_fails() -> None:
    assert check_policy_consistency("- Đổi ý trong 7 ngày", [])["reason"] == "no_source"


def test_reviewer_with_real_checker_passes_quote_and_blocks_wrong_duration() -> None:
    state = {"answer": QUOTE, "citation_ok": True, "retrieved_chunks": [CHUNKS["doc#3"], CHUNKS["doc#10"]]}
    assert reviewer(state) == {}
    blocked = reviewer({**state, "answer": QUOTE.replace("7 ngày", "30 ngày")})
    assert blocked["needs_handoff"] is True and blocked["fallback_reason"] == "policy_review"