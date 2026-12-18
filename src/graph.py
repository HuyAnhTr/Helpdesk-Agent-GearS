"""Ghép phân loại, điều phối tool, chính sách và bộ nhớ khách hàng."""

from collections.abc import Callable
from typing import Literal

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy

from src.llm_client import MAX_RETRIES, LLMError, TransientLLMError, retry_scope, should_retry
from src.nodes.audit_log import audit_log
from src.nodes.classify import classify_intent
from src.nodes.fallback import fallback
from src.nodes.guard import guard
from src.nodes.rag_policy import answer_policy
from src.nodes.refund import refund_approval, refund_execute, refund_lookup, refund_prepare
from src.nodes.run_tools import run_tools
from src.nodes.tool_agent import tool_agent
from src.nodes.turn_memory import begin_turn, save_memory
from src.nodes.verify_citations import verify_citations
from src.state import HelpdeskState, TurnInput

LLM_RETRY = RetryPolicy(
    max_attempts=MAX_RETRIES + 1,
    initial_interval=0.5,
    backoff_factor=2.0,
    retry_on=TransientLLMError,
)


def llm_node(node: Callable[[HelpdeskState], HelpdeskState | dict]):
    """Để LangGraph thử lại lỗi tạm thời, sau đó giữ phản hồi an toàn của từng node."""
    def run(state: HelpdeskState, runtime: Runtime) -> HelpdeskState | dict:
        attempt = runtime.execution_info.node_attempt
        with retry_scope(LLM_RETRY.max_attempts - attempt):
            try:
                return node(state)
            except LLMError as error:
                if should_retry(error):
                    raise
                return {"fallback_reason": "service_error"}

    return run


def after_guard(state: HelpdeskState) -> Literal["fallback", "classify"]:
    return "fallback" if state["blocked"] else "classify"


def after_classify(
    state: HelpdeskState,
) -> Literal["rag_policy", "tool_agent", "refund_lookup", "fallback"]:
    if state.get("fallback_reason") or state["schema_error"]:
        return "fallback"
    if state["intent"] == "hoan_tien_doi_tra":
        return "refund_lookup"
    if state["intent"] == "hoi_chinh_sach":
        return "rag_policy"
    if state["intent"] in {"tra_don", "kiem_ton", "tao_ticket"}:
        return "tool_agent"
    return "fallback"


def after_agent(state: HelpdeskState) -> Literal["run_tools", "save_memory", "audit_log"]:
    # Các node tool đã gọi fallback để lưu cùng phản hồi vào lịch sử hội thoại.
    if state.get("fallback_reason"):
        return "audit_log"
    return "run_tools" if state["messages"][-1].get("tool_calls") else "save_memory"


def after_tools(state: HelpdeskState) -> Literal["tool_agent", "audit_log"]:
    return "audit_log" if state.get("fallback_reason") else "tool_agent"


def after_policy(state: HelpdeskState) -> Literal["fallback", "verify_citations"]:
    return "fallback" if state.get("fallback_reason") else "verify_citations"


def after_lookup(state: HelpdeskState) -> Literal["refund_prepare", "audit_log"]:
    return "refund_prepare" if state.get("verified_order_id") else "audit_log"


def after_prepare(state: HelpdeskState) -> Literal["refund_approval", "audit_log"]:
    return "refund_approval" if state.get("refund_proposal") is not None else "audit_log"


def after_approval(state: HelpdeskState) -> Literal["refund_execute", "audit_log"]:
    return "refund_execute" if state.get("approved") is True else "audit_log"


def after_reviewer(state: HelpdeskState) -> Literal["audit_log", "save_memory"]:
    return "audit_log" if state.get("needs_handoff") else "save_memory"


def build_graph(*, enable_reviewer: bool = False):
    """Tái sử dụng graph và thread_id giữa các lượt cùng phiên.

    Truyền user_text mới mỗi lượt, customer_id=None cho khách ẩn danh.
    Guard chạy tự động. Caller có thể chặn thêm một lượt bằng blocked=True.
    Đổi thread_id khi mở phiên mới. session_id mặc định lấy từ thread_id.
    Bật enable_reviewer để đối chiếu nội dung sau bước kiểm trích dẫn (NC #10).
    Lấy run_id từ kết quả. audit_trace là dòng đã lưu trong runs/trace_<run_id>.jsonl,
    hoặc None khi đang chờ duyệt hay khi không ghi được tệp.
    """
    graph = StateGraph(HelpdeskState, input_schema=TurnInput)
    graph.add_node("begin_turn", begin_turn)
    graph.add_node("guard", guard)
    graph.add_node("fallback", fallback)
    graph.add_node("classify", llm_node(classify_intent), retry_policy=LLM_RETRY)
    graph.add_node("tool_agent", llm_node(tool_agent), retry_policy=LLM_RETRY)
    graph.add_node("run_tools", run_tools)
    graph.add_node("rag_policy", llm_node(answer_policy), retry_policy=LLM_RETRY)
    graph.add_node("verify_citations", verify_citations)
    graph.add_node("refund_lookup", refund_lookup)
    graph.add_node("refund_prepare", llm_node(refund_prepare), retry_policy=LLM_RETRY)
    graph.add_node("refund_approval", refund_approval)
    graph.add_node("refund_execute", refund_execute)
    graph.add_node("save_memory", llm_node(save_memory), retry_policy=LLM_RETRY)
    graph.add_node("audit_log", audit_log)

    graph.add_edge(START, "begin_turn")
    graph.add_edge("begin_turn", "guard")
    graph.add_conditional_edges("guard", after_guard)
    graph.add_conditional_edges("classify", after_classify)
    graph.add_conditional_edges("tool_agent", after_agent)
    graph.add_conditional_edges("run_tools", after_tools)
    graph.add_conditional_edges("rag_policy", after_policy)
    if enable_reviewer:
        from src.nodes.reviewer import reviewer

        graph.add_node("reviewer", reviewer)
        graph.add_edge("verify_citations", "reviewer")
        graph.add_conditional_edges("reviewer", after_reviewer)
    else:
        graph.add_edge("verify_citations", "save_memory")
    graph.add_conditional_edges("refund_lookup", after_lookup)
    graph.add_conditional_edges("refund_prepare", after_prepare)
    graph.add_conditional_edges("refund_approval", after_approval)
    graph.add_edge("refund_execute", "save_memory")
    graph.add_edge("fallback", "audit_log")
    graph.add_edge("save_memory", "audit_log")
    graph.add_edge("audit_log", END)
    return graph.compile(checkpointer=InMemorySaver())


def draw_mermaid(*, enable_reviewer: bool = False) -> str:
    """Sinh mã Mermaid từ graph thực tế cho README, không gọi LLM."""
    return build_graph(enable_reviewer=enable_reviewer).get_graph().draw_mermaid()
