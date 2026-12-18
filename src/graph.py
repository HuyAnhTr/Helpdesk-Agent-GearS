"""Ghép phân loại, điều phối tool, chính sách và bộ nhớ khách hàng."""

from typing import Literal

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from src.nodes.classify import classify_intent
from src.nodes.guard import guard
from src.nodes.rag_policy import answer_policy
from src.nodes.refund import refund_approval, refund_execute, refund_prepare
from src.nodes.run_tools import run_tools
from src.nodes.tool_agent import tool_agent
from src.nodes.turn_memory import begin_turn, save_memory
from src.nodes.verify_citations import verify_citations
from src.state import HelpdeskState, TurnInput


def after_classify(
    state: HelpdeskState,
) -> Literal["rag_policy", "tool_agent", "refund_prepare", "save_memory", "__end__"]:
    if state["schema_error"]:
        return END
    if state["intent"] == "hoan_tien_doi_tra":
        return "refund_prepare"
    if state["intent"] == "hoi_chinh_sach":
        return "rag_policy"
    if state["intent"] in {"tra_don", "kiem_ton", "tao_ticket"}:
        return "tool_agent"
    return "save_memory"


def after_agent(state: HelpdeskState) -> Literal["run_tools", "save_memory"]:
    return "run_tools" if state["messages"][-1].get("tool_calls") else "save_memory"


def after_tools(state: HelpdeskState) -> Literal["tool_agent", "save_memory"]:
    return "save_memory" if state.get("error_message") else "tool_agent"


def build_graph():
    """Tái sử dụng graph và thread_id giữa các lượt cùng phiên.

    Truyền user_text mới mỗi lượt, customer_id=None cho khách ẩn danh.
    Guard chạy tự động. Caller có thể chặn thêm một lượt bằng blocked=True.
    Đổi thread_id khi mở phiên mới. session_id mặc định lấy từ thread_id.
    """
    graph = StateGraph(HelpdeskState, input_schema=TurnInput)
    graph.add_node("begin_turn", begin_turn)
    graph.add_node("guard", guard)
    graph.add_node("classify", classify_intent)
    graph.add_node("tool_agent", tool_agent)
    graph.add_node("run_tools", run_tools)
    graph.add_node("rag_policy", answer_policy)
    graph.add_node("verify_citations", verify_citations)
    graph.add_node("refund_prepare", refund_prepare)
    graph.add_node("refund_approval", refund_approval)
    graph.add_node("refund_execute", refund_execute)
    graph.add_node("save_memory", save_memory)

    graph.add_edge(START, "begin_turn")
    graph.add_edge("begin_turn", "guard")
    graph.add_conditional_edges(
        "guard",
        lambda state: state["blocked"],
        {True: END, False: "classify"},
    )
    graph.add_conditional_edges("classify", after_classify)
    graph.add_conditional_edges("tool_agent", after_agent)
    graph.add_conditional_edges("run_tools", after_tools)
    graph.add_edge("rag_policy", "verify_citations")
    graph.add_edge("verify_citations", "save_memory")
    graph.add_conditional_edges(
        "refund_prepare",
        lambda state: state.get("refund_proposal") is not None,
        {True: "refund_approval", False: END},
    )
    graph.add_conditional_edges(
        "refund_approval",
        lambda state: state.get("approved") is True,
        {True: "refund_execute", False: END},
    )
    graph.add_edge("refund_execute", "save_memory")
    graph.add_edge("save_memory", END)
    return graph.compile(checkpointer=InMemorySaver())
