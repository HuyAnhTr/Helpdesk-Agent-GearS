"""Điểm kết thúc chung sau khi graph đã có kết quả của lượt."""

import logging

from src.audit import write_trace
from src.state import HelpdeskState

logger = logging.getLogger(__name__)


def audit_log(state: HelpdeskState) -> HelpdeskState:
    """Không chạy lại giao dịch đã hoàn tất nếu gặp lỗi ghi nhật ký."""
    try:
        trace = write_trace(state)
    except OSError:
        logger.error("Không ghi được nhật ký của lượt vừa xử lý.")
        trace = None
    return {"audit_trace": trace, "last_run_id": state["run_id"]}
