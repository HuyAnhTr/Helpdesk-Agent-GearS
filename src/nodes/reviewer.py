"""TV1-16: kiểm nội dung từng dòng sau bước kiểm mã trích dẫn."""

import logging
import re

from src.nodes.fallback import fallback
from src.nodes.rag_policy import NO_EVIDENCE_ANSWER
from src.nodes.verify_citations import CITATION_PATTERN
from src.rag.retriever import RetrievedChunk
from src.state import HelpdeskState

logger = logging.getLogger(__name__)


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split()).removeprefix("- ").removesuffix(".")


def _quoted_sentence(line: str, chunks: list[RetrievedChunk]) -> bool:
    """Khi chưa có TV23-30, chỉ chấp nhận nguyên câu từ một đoạn đã dẫn."""
    claim = _normalize(CITATION_PATTERN.sub("", line))
    return bool(claim) and any(
        claim == _normalize(sentence)
        for chunk in chunks
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", chunk["content"])
    )


def _check_line(line: str, chunks: list[RetrievedChunk]) -> bool:
    """Giao diện TV23-30 dự kiến: check_policy_consistency(line, chunks) → bool hoặc {"ok": bool}."""
    try:
        from src.rag.policy_checks import check_policy_consistency
    except ModuleNotFoundError as error:
        if error.name != "src.rag.policy_checks":
            raise
        return _quoted_sentence(line, chunks)

    verdict = check_policy_consistency(line, chunks)
    return verdict is True or (isinstance(verdict, dict) and verdict.get("ok") is True)


def _supported(answer: str, chunks: list[RetrievedChunk]) -> bool:
    by_id = {chunk["doc_id"]: chunk for chunk in chunks}
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    for line in lines:
        ids = [tag[1:-1] for tag in CITATION_PATTERN.findall(line)]
        if not ids or any(doc_id not in by_id for doc_id in ids):
            return False
        # Không lấy căn cứ từ đoạn khác chỉ vì nó cũng nằm trong top-k.
        if not _check_line(line, [by_id[doc_id] for doc_id in dict.fromkeys(ids)]):
            return False
    return bool(lines)


def reviewer(state: HelpdeskState) -> HelpdeskState:
    """Không gửi bản nháp chưa xác minh, không tự mở phiếu khi khách chưa yêu cầu."""
    answer = state.get("answer", "")
    if answer == NO_EVIDENCE_ANSWER:
        return {"needs_handoff": True}
    if state.get("citation_ok") is True:
        try:
            if _supported(answer, state.get("retrieved_chunks", [])):
                return {}
        except Exception:
            # Không ghi chi tiết ngoại lệ có thể chứa bản nháp hoặc dữ liệu khách.
            logger.warning("Không kiểm tra được nội dung chính sách. Cần nhân viên xác nhận.")
    return fallback({"fallback_reason": "policy_review"})
