"""Khởi tạo lượt trước guard và lưu thông tin khách khi kết thúc."""

import logging

from langchain_core.runnables import RunnableConfig

from src import memory
from src.llm_client import LLMError
from src.nodes.tool_agent import MAX_AGENT_STEPS
from src.state import HelpdeskState

logger = logging.getLogger(__name__)


def begin_turn(state: HelpdeskState, config: RunnableConfig) -> HelpdeskState:
    """Chỉ chạy từ START, trước khi phân loại tin nhắn mới."""
    session_id = state.get("session_id") or str(config["configurable"]["thread_id"])
    return {
        "session_id": session_id,
        "turn": state.get("turn", 0) + 1,
        "memory_context": "",
        "steps_left": MAX_AGENT_STEPS,
        "tool_signatures": [],
        "ticket_id": None,
        "turn_message_start": len(state.get("messages", [])),
        "retrieved_chunks": [],
        "citation_ok": None,
        "answer": "",
        "error_message": None,
        "intent": None,
        "order_id": None,
        "phone": None,
        "schema_error": False,
        "fallback_reason": None,
        "needs_handoff": False,
        "refund_proposal": None,
        "refund_id": None,
        "approval": None,
        "approved": None,
    }


def save_memory(state: HelpdeskState) -> HelpdeskState:
    """Chỉ trích fact từ câu khách vừa gửi. Lỗi trích fact không làm mất câu trả lời."""
    if not state.get("customer_id") or state.get("blocked") or state.get("schema_error"):
        return {}
    try:
        memory.remember(
            customer_id=state["customer_id"],
            user_text=state["user_text"],
            session_id=state["session_id"],
            turn=state["turn"],
        )
    except (LLMError, OSError):
        logger.warning("Không lưu được thông tin khách ở lượt này.")
    return {}
