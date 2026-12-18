"""Node kiểm trích dẫn bằng code, không dùng LLM (TV23-25, tính năng 6).

Câu trả lời chính sách chỉ được gửi khi:
1. mỗi dòng (mỗi ý chính) có ít nhất một [doc#n] trên cùng dòng;
2. mọi mã [doc#n] nằm trong tập đoạn vừa truy hồi ở lượt này;
3. không có mã viết sai dạng như [doc#03] hay [doc 3].
Sai bất kỳ điều nào thì thay bằng câu trả lời thiếu căn cứ (hợp đồng mục 5).
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from src.nodes.rag_policy import NO_EVIDENCE_ANSWER
from src.state import HelpdeskState

CITATION_PATTERN = re.compile(r"\[doc#[1-9][0-9]*\]")
LOOSE_CITATION_PATTERN = re.compile(r"doc\s*#?\s*[0-9]+", re.IGNORECASE)


def check_citations(answer: str, allowed_ids: Iterable[str]) -> dict[str, Any]:
    """Kiểm một câu trả lời. Trả ok cùng danh sách lỗi để test và debug."""
    allowed = set(allowed_ids)
    lines = [line.strip() for line in answer.splitlines() if line.strip()]

    cited_ids: list[str] = []
    for match in CITATION_PATTERN.findall(answer):
        doc_id = match[1:-1]
        if doc_id not in cited_ids:
            cited_ids.append(doc_id)

    unknown_ids = [doc_id for doc_id in cited_ids if doc_id not in allowed]
    uncited_lines = [line for line in lines if not CITATION_PATTERN.search(line)]
    # Bỏ các mã đúng dạng đi, phần còn lại mà vẫn giống "doc#n" là mã viết sai.
    malformed = LOOSE_CITATION_PATTERN.findall(CITATION_PATTERN.sub(" ", answer))

    return {
        "ok": bool(lines) and not unknown_ids and not uncited_lines and not malformed,
        "cited_ids": cited_ids,
        "unknown_ids": unknown_ids,
        "uncited_lines": uncited_lines,
        "malformed": malformed,
    }


def verify_citations(state: HelpdeskState) -> dict[str, Any]:
    """Trả citation_ok. Khi không đạt, thay answer bằng câu trả lời thiếu căn cứ."""
    answer = state.get("answer") or ""
    if answer == NO_EVIDENCE_ANSWER:
        return {"citation_ok": True}

    allowed_ids = [chunk["doc_id"] for chunk in state.get("retrieved_chunks") or []]
    if check_citations(answer, allowed_ids)["ok"]:
        return {"citation_ok": True}
    return {"citation_ok": False, "answer": NO_EVIDENCE_ANSWER}