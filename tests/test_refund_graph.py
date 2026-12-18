"""Kiểm thử HITL thật trên InMemorySaver, thay LLM và cô lập kho JSON."""

import json
import shutil
from unittest.mock import Mock

import pytest
from langgraph.types import Command

from src import memory
from src.graph import build_graph
from src.llm_client import LLMError
from src.nodes import classify, refund
from src.skill_loader import SkillLoadError
from src.tools import registry, storage

CONFIG = {"configurable": {"thread_id": "demo11"}}
C07 = {
    "user_text": "Đơn GS-1005 bàn phím cơ K87 mình nhận ngày 15/12 bị liệt phím do lỗi nhà sản xuất, cho mình yêu cầu hoàn tiền toàn bộ đơn nhé.",
    "customer_id": "KH04",
    "run_id": "demo11_turn1",
}
APPROVE = {"approved": True, "approved_by": "NV01"}
DETAILS = {
    "requested_action": "refund", "reason": "loi_nha_san_xuat",
    "seal_status": None, "item_used": None,
}


def intent(order_id, phone=None):
    return json.dumps({"intent": "hoan_tien_doi_tra", "order_id": order_id, "phone": phone})


@pytest.fixture
def graph(tmp_path, monkeypatch):
    copy = tmp_path / "data"
    shutil.copytree(storage.DATA_DIR, copy)
    monkeypatch.setattr(storage, "DATA_DIR", copy)
    storage.reset_eval_state()
    monkeypatch.setattr(memory, "structured", Mock(return_value='{"facts":[]}'))
    monkeypatch.setattr(classify, "structured", Mock(return_value=intent("GS-1005")))
    monkeypatch.setattr(refund, "structured", Mock(return_value=json.dumps(DETAILS)))
    monkeypatch.setattr(registry, "call_tool", Mock(wraps=registry.call_tool))
    return build_graph()


def snapshot():
    return {p.name: p.read_bytes() for p in storage.DATA_DIR.glob("*.json")}


@pytest.mark.parametrize("approved", [False, True])
def test_c07_pause_and_resume(graph, approved, runs_dir):
    before = snapshot()
    waiting = graph.invoke(C07, CONFIG)
    assert waiting["audit_trace"] is None and not list(runs_dir.glob("*.jsonl"))
    prompt = waiting["__interrupt__"][0].value
    assert (prompt["order_id"], prompt["amount_vnd"]) == ("GS-1005", 1490000)
    assert waiting["approved"] is None and waiting["approval"] is None
    assert snapshot() == before
    assert graph.get_state(CONFIG).next == ("refund_approval",)
    assert [e["tool"] for e in waiting["audit_events"]] == ["lookup_order", "check_refund"]
    assert "## Workflow" in refund.structured.call_args.args[0][0]["content"]
    assert refund.structured.call_args.args[0][-1]["content"] == C07["user_text"]
    assert not memory.structured.called

    decision = {"approved": approved, "approved_by": "NV01"}
    result = graph.invoke(Command(resume=decision), CONFIG)
    assert result["turn"] == 1 and result["run_id"] == C07["run_id"]
    assert result["approved"] is approved and result["blocked"] is False
    assert result["approval"] == {**waiting["refund_proposal"], **decision}
    assert not graph.get_state(CONFIG).next
    refund.structured.assert_called_once()
    classify.structured.assert_called_once()
    tools = ["lookup_order", "check_refund"] + (["execute_refund"] if approved else [])
    assert [call.args[0] for call in registry.call_tool.call_args_list] == tools
    assert [event["tool"] for event in result["audit_events"]] == tools
    (path,) = runs_dir.glob("*.jsonl")
    assert path.name == "trace_demo11_turn1.jsonl"
    trace = json.loads(path.read_text(encoding="utf-8"))
    assert trace == result["audit_trace"]
    assert trace["approved"] is approved and trace["run_id"] == C07["run_id"]
    assert trace["tool_calls"] == result["audit_events"]
    if not approved:
        assert snapshot() == before
        assert "từ chối" in result["answer"]
        return
    assert registry.call_tool.call_args.kwargs["internal"] is True
    assert result["audit_events"][-1]["side_effect_level"] == 3
    (record,) = storage.read_json("hoan_tien.json")
    assert record["amount_vnd"] == 1490000 and record["approved_by"] == "NV01"
    assert record["refund_id"] == result["refund_id"]
    assert record["refund_id"] in result["answer"] and "3–7" in result["answer"]
    orders = storage.read_json("don_hang.json")
    assert next(o for o in orders if o["order_id"] == "GS-1005")["status"] == "da_hoan_tien"

    # Lượt mới không kế thừa quyết định duyệt trước đó.
    again = graph.invoke({**C07, "run_id": "demo11_turn2"}, CONFIG)
    assert not again.get("__interrupt__") and again["approved"] is None
    assert again["refund_proposal"] is None and again["refund_id"] is None
    assert len(storage.read_json("hoan_tien.json")) == 1


@pytest.mark.parametrize("decision", [
    {"approved": "true", "approved_by": "NV01"}, {"approved": True},
    {"approved": True, "approved_by": " "}, {**APPROVE, "amount_vnd": 1},
    {**APPROVE, "order_id": "GS-1006"}, "y", True,
])
def test_fail_closed_on_invalid_staff_response(graph, decision):
    before = snapshot()
    assert graph.invoke(C07, CONFIG)["__interrupt__"]
    result = graph.invoke(Command(resume=decision), CONFIG)
    assert result["approved"] is False and result["approval"] is None
    assert snapshot() == before
    assert registry.call_tool.call_count == 2


@pytest.mark.parametrize("order_id, change, expected", [
    ("GS-1010", {}, "15 ngày"),
    ("GS-1011", {}, "Thẻ cào"),
    ("GS-1003", {}, "đã giao"),
    ("GS-1019", {}, "đã được hoàn"),
    ("GS-1013", {}, "miếng dán"),
    ("GS-1005", {"reason": "doi_y"}, "niêm phong"),
    ("GS-1005", {"requested_action": "exchange"}, "nhân viên"),
    ("GS-1005", {"requested_action": "staff_review"}, "nhân viên"),
    ("GS-1005", {"reason": None}, "lỗi hay"),
    ("GS-1005", {"requested_action": None}, "đổi hàng hay"),
])
def test_ineligible_or_incomplete_never_waits_or_writes(graph, order_id, change, expected):
    before = snapshot()
    classify.structured.return_value = intent(order_id)
    refund.structured.return_value = json.dumps({**DETAILS, **change})
    result = graph.invoke({"user_text": f"Đổi trả {order_id}"}, CONFIG)
    assert not result.get("__interrupt__") and result["refund_proposal"] is None
    assert expected in result["answer"]
    review = change.get("requested_action") in {"exchange", "staff_review"}
    assert result["needs_handoff"] is review
    assert result["fallback_reason"] == ("staff_review" if review else None)
    assert snapshot() == before


def test_opened_seal_uses_tool_amount(graph):
    classify.structured.return_value = intent("GS-1015")
    refund.structured.return_value = json.dumps({**DETAILS, "reason": "doi_y", "seal_status": "da_boc_seal"})
    waiting = graph.invoke({"user_text": "Hoàn đơn GS-1015 vì đổi ý, đã bóc seal"}, CONFIG)
    assert waiting["__interrupt__"][0].value["amount_vnd"] == 2290000 * 85 // 100


def test_order_must_match_current_customer_and_input(graph):
    for values in ({"customer_id": "KH01"}, {"user_text": "Hoàn đơn GS-1006"}):
        result = graph.invoke({**C07, **values}, CONFIG)
        assert not result.get("__interrupt__")
    refund.structured.assert_not_called()


def test_invalid_skill_or_extraction_cannot_authorize(graph, monkeypatch):
    before = snapshot()
    refund.structured.return_value = json.dumps({**DETAILS, **APPROVE})
    assert not graph.invoke(C07, CONFIG).get("__interrupt__")
    monkeypatch.setattr(refund, "load_skill_text", Mock(side_effect=SkillLoadError("missing")))
    assert not graph.invoke(C07, CONFIG).get("__interrupt__")
    assert snapshot() == before


def test_service_error_preserves_lookup_without_approval_or_write(graph):
    before = snapshot()
    refund.structured.side_effect = LLMError("private_detail")
    result = graph.invoke(C07, CONFIG)
    assert result["fallback_reason"] == "service_error" and result["needs_handoff"]
    assert "dịch vụ" in result["answer"] and "private_detail" not in result["answer"]
    assert [event["tool"] for event in result["audit_events"]] == ["lookup_order"]
    assert not result.get("__interrupt__") and result["refund_proposal"] is None
    assert snapshot() == before


def test_recheck_after_price_change(graph):
    assert graph.invoke(C07, CONFIG)["__interrupt__"]
    orders = storage.read_json("don_hang.json")
    next(o for o in orders if o["order_id"] == "GS-1005")["total_vnd"] += 1
    storage.write_json("don_hang.json", orders)
    before = snapshot()
    result = graph.invoke(Command(resume=APPROVE), CONFIG)
    assert result["error_message"] == "not_eligible" and result["refund_id"] is None
    assert snapshot() == before


def test_two_pending_threads_cannot_refund_twice(graph):
    other = {"configurable": {"thread_id": "other"}}
    for config in (CONFIG, other):
        assert graph.invoke(C07, config)["__interrupt__"]
    graph.invoke(Command(resume=APPROVE), CONFIG)
    result = graph.invoke(Command(resume=APPROVE), other)
    assert result["error_message"] == "already_refunded"
    assert len(storage.read_json("hoan_tien.json")) == 1
