"""Kiểm nội dung từng ý chính sách so với đoạn được trích dẫn (TV23-30, NC #10).

Kiểm bằng code, không gọi LLM. Ba luật, chạy theo thứ tự:
1. Mọi con số có đơn vị trong ý (7 ngày, 85%, 25.000đ...) phải có trong đoạn được dẫn.
2. Câu nguồn chứa con số đó không được nói về điều kiện khác loại
   (nguyên seal và bóc seal, lỗi nhà sản xuất và đổi ý, cùng tỉnh, khác tỉnh và vùng xa).
3. Ít nhất một nửa số từ của ý phải xuất hiện trong đoạn được dẫn.

Giới hạn: không bắt được số viết bằng chữ ("một tuần") và câu phủ định đảo nghĩa
không kèm con số. Khi không chắc, reviewer chuyển nhân viên thay vì gửi câu trả lời.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping, Sequence

from src.rag.retriever import tokenize

MIN_OVERLAP = 0.5

CITATION_TAG = re.compile(r"\[doc#[0-9]+\]")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")
QUANTITY = re.compile(
    r"(?<![0-9.,])([0-9]{1,3}(?:\.[0-9]{3})+|[0-9]+)"
    r"(?:\s*(?:-|den|toi)\s*([0-9]+))?"
    r"\s*(%|phan tram|ngay|gio|phut|thang|nam|lan|kg|cm|dong|vnd|d)(?![a-z])"
)
UNITS = {"phan tram": "%", "dong": "vnd", "vnd": "vnd", "d": "vnd"}

# Mỗi nhóm gồm các điều kiện loại trừ nhau. Chuỗi đã bỏ dấu, viết thường.
CONDITION_GROUPS = {
    "seal": {"nguyen_seal": ("nguyen seal", "chua boc"), "boc_seal": ("boc seal",)},
    "ly_do": {"loi_nsx": ("nha san xuat",), "doi_y": ("doi y",)},
    "khu_vuc": {"cung_tinh": ("cung tinh",), "khac_tinh": ("khac tinh",), "vung_xa": ("vung xa", "dao")},
}


def _plain(text: str) -> str:
    """Bỏ dấu, viết thường, đổi đ thành d và gộp khoảng trắng. Giữ số và dấu câu."""
    text = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.replace("–", "-").replace("—", "-").split())


def quantities(text: str) -> set[tuple[int, str]]:
    """Lấy các cặp (số, đơn vị). Khoảng "3 đến 7 ngày" cho cả 3 ngày và 7 ngày."""
    found = set()
    for first, second, unit in QUANTITY.findall(_plain(text)):
        unit = UNITS.get(unit, unit)
        for number in (first, second):
            if number:
                found.add((int(number.replace(".", "")), unit))
    return found


def conditions(text: str) -> dict[str, set[str]]:
    """Trả {nhóm: {điều kiện}} có mặt trong câu. "chưa bóc seal" tính là nguyên seal."""
    plain = _plain(text).replace("chua boc seal", "nguyen seal")
    found: dict[str, set[str]] = {}
    for group, options in CONDITION_GROUPS.items():
        for name, phrases in options.items():
            if any(re.search(rf"(?<![a-z]){re.escape(p)}(?![a-z])", plain) for p in phrases):
                found.setdefault(group, set()).add(name)
    return found


def _sentences(chunks: Sequence[Mapping[str, Any]]) -> list[str]:
    return [s for chunk in chunks for s in SENTENCE_SPLIT.split(chunk.get("content", "")) if s.strip()]


def _conflicts(claim: dict[str, set[str]], sentence: dict[str, set[str]]) -> bool:
    """Câu nguồn nói về nhóm điều kiện mà ý cũng nói, nhưng không có điều kiện nào trùng."""
    return any(group in sentence and not (names & sentence[group]) for group, names in claim.items())


def _result(ok: bool, reason: str | None, detail: str) -> dict[str, Any]:
    return {"ok": ok, "reason": reason, "detail": detail}


def check_policy_consistency(line: str, chunks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Kiểm một ý trả lời với các đoạn mà chính ý đó trích dẫn.

    Trả {"ok": bool, "reason": str | None, "detail": str}. reason là một trong
    empty_claim, no_source, unsupported_number, condition_conflict, low_overlap.
    """
    claim = CITATION_TAG.sub("", line).strip().removeprefix("-").strip()
    if not claim:
        return _result(False, "empty_claim", "Ý trả lời không có nội dung.")
    if not chunks:
        return _result(False, "no_source", "Ý trả lời không có đoạn nguồn để đối chiếu.")

    sentences = _sentences(chunks)
    claim_conditions = conditions(claim)
    for quantity in sorted(quantities(claim)):
        support = [s for s in sentences if quantity in quantities(s)]
        if not support:
            return _result(False, "unsupported_number", f"Không thấy {quantity[0]} {quantity[1]} trong đoạn được dẫn.")
        if all(_conflicts(claim_conditions, conditions(s)) for s in support):
            return _result(False, "condition_conflict", f"{quantity[0]} {quantity[1]} trong nguồn áp dụng cho điều kiện khác.")

    source_conditions = conditions(" ".join(sentences))
    if _conflicts(claim_conditions, source_conditions):
        return _result(False, "condition_conflict", "Điều kiện trong ý không có trong đoạn được dẫn.")

    claim_tokens = set(tokenize(claim))
    source_tokens = set(tokenize(" ".join(f"{c.get('title', '')} {c.get('content', '')}" for c in chunks)))
    overlap = len(claim_tokens & source_tokens) / len(claim_tokens) if claim_tokens else 0.0
    if overlap < MIN_OVERLAP:
        return _result(False, "low_overlap", f"Chỉ {overlap:.0%} từ của ý có trong đoạn được dẫn.")
    return _result(True, None, "Khớp với đoạn được dẫn.")