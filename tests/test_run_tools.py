"""TV1-09: chạy tool thật trên bản sao dữ liệu, giả lập các phản hồi LLM."""

import json
import shutil
from unittest.mock import Mock

import pytest

from src import memory
from src.graph import build_graph
from src.llm_client import LLMError
from src.nodes import classify, tool_agent
from src.nodes.run_tools import LOOP_DETECTED, run_tools
from src.tools import registry, storage


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    copy = tmp_path / "data"
    shutil.copytree(storage.DATA_DIR, copy)
    monkeypatch.setattr(storage, "DATA_DIR", copy)
    monkeypatch.setattr(memory, "structured", Mock(return_value='{"facts":[]}'))
    monkeypatch.setattr(classify, "structured", Mock(return_value=json.dumps({
        "intent": "tra_don", "order_id": "GS-1001", "phone": None,
    })))


def call(call_id, name, arguments):
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}


def request(*calls):
    return {"role": "assistant", "content": None, "tool_calls": list(calls)}


def answer(text):
    return {"role": "assistant", "content": text}


ORDER = call("order", "lookup_order", {"order_id": "GS-1001"})
STOCK = call("stock", "check_stock", {"product_id": "SP02"})
TICKET = call("write", "create_ticket", {"customer_id": "KH01", "issue": "Hỗ trợ kết nối"})
CONFIG = {"configurable": {"thread_id": "demo09"}}


def test_batch_replies_reach_model_and_audit_has_only_metadata(monkeypatch):
    model = Mock(side_effect=[request(ORDER, STOCK), answer("Đơn đang chờ xác nhận. SP02 hết hàng.")])
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    result = build_graph().invoke({"user_text": "Tra đơn GS-1001 và tồn kho SP02"}, CONFIG)
    assert result["answer"] == "Đơn đang chờ xác nhận. SP02 hết hàng."
    assert result["steps_left"] == tool_agent.MAX_AGENT_STEPS - 2
    sent = model.call_args.args[0]
    assert sent[-3] == request(ORDER, STOCK)
    assert [m["tool_call_id"] for m in sent[-2:]] == ["order", "stock"]
    assert all(m["role"] == "tool" for m in sent[-2:])
    assert json.loads(sent[-2]["content"])["data"]["orders"][0]["order_id"] == "GS-1001"
    assert json.loads(sent[-1]["content"])["data"]["products"][0]["stock"] == 0
    events = result["audit_events"]
    assert [e["tool"] for e in events] == ["lookup_order", "check_stock"]
    assert [e["tool_call_id"] for e in events] == ["order", "stock"]
    for event in events:
        assert set(event) == {"tool_call_id", "tool", "side_effect_level", "ok", "error", "latency_ms"}
        assert event["ok"] and event["error"] is None
        assert event["side_effect_level"] == 1 and event["latency_ms"] >= 0


def test_loop_stops_across_steps_and_resets_on_new_turn(monkeypatch):
    original = call("a", "lookup_order", {"order_id": "GS-1001", "phone": "0900000001"})
    repeat = call("b", "lookup_order", '{"phone":"0900000001", "order_id":"GS-1001"}')
    model = Mock(side_effect=[request(original), request(repeat), request(original), answer("Đã tra lại.")])
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    dispatch = Mock(wraps=registry.call_tool)
    monkeypatch.setattr(registry, "call_tool", dispatch)
    graph = build_graph()
    first = graph.invoke({"user_text": "Đơn GS-1001?"}, CONFIG)
    assert first["answer"] == first["error_message"] == LOOP_DETECTED
    assert first["fallback_reason"] == "tool_loop" and first["needs_handoff"]
    assert dispatch.call_count == 1 and model.call_count == 2
    assert first["messages"][-2]["tool_call_id"] == "b"
    assert len(first["audit_events"]) == 1
    assert first["audit_trace"]["tool_calls"] == first["audit_events"]
    second = graph.invoke({"user_text": "Tra lại đơn GS-1001"}, CONFIG)
    assert dispatch.call_count == 2
    assert second["answer"] == "Đã tra lại."
    assert first["run_id"] != second["run_id"]
    assert len(second["audit_events"]) == 2
    assert second["audit_trace"]["tool_calls"] == second["audit_events"][1:]
    assert second["error_message"] is None
    assert second["fallback_reason"] is None and not second["needs_handoff"]


def test_duplicate_in_batch_matches_all_ids_and_skips_later_write():
    duplicate = {**ORDER, "id": "order2"}
    result = run_tools({
        "messages": [request(ORDER, duplicate, TICKET)],
        "intent": "tao_ticket", "customer_id": "KH01",
    })
    replies = [m for m in result["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in replies] == ["order", "order2", "write"]
    assert [json.loads(m["content"])["ok"] for m in replies] == [True, False, False]
    assert storage.read_json("phieu_ho_tro.json") == []


@pytest.mark.parametrize("bad", ["{", "null", "[]", '{"order_id":"GS-9999"}'])
def test_invalid_or_missing_order_is_reported_and_can_be_corrected(bad, monkeypatch):
    invalid = call("bad", "lookup_order", bad)
    model = Mock(side_effect=[request(invalid), request(ORDER), answer("Đã tìm thấy.")])
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    result = build_graph().invoke({"user_text": "Tra đơn GS-1001"}, CONFIG)
    error_message = model.call_args_list[1].args[0][-1]
    assert error_message["tool_call_id"] == "bad"
    error = json.loads(error_message["content"])
    assert set(error) == {"ok", "error", "hint"} and error["ok"] is False
    first, second = result["audit_events"]
    assert result["audit_trace"]["tool_calls"] == [first, second]
    assert first["error"] == error["error"] and second["ok"]
    assert result["answer"] == "Đã tìm thấy."


def test_ticket_created_once_and_reaches_model(monkeypatch):
    classify.structured.return_value = '{"intent":"tao_ticket","order_id":null,"phone":null}'
    model = Mock(side_effect=[request(TICKET), answer("Đã tạo phiếu TK-0001.")])
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    state = build_graph().invoke({"customer_id": "KH01", "user_text": "Tạo phiếu hỗ trợ kết nối"}, CONFIG)
    (record,) = storage.read_json("phieu_ho_tro.json")
    assert record["customer_id"] == "KH01"
    assert json.loads(model.call_args.args[0][-1]["content"])["data"]["ticket_id"] == record["ticket_id"]
    assert state["audit_events"][0]["side_effect_level"] == 2
    memory.structured.assert_called_once()


def test_repeated_ticket_returns_confirmed_id_without_second_write(monkeypatch):
    classify.structured.return_value = '{"intent":"tao_ticket","order_id":null,"phone":null}'
    repeat = {**TICKET, "id": "write-again"}
    model = Mock(side_effect=[request(TICKET), request(repeat)])
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    dispatch = Mock(wraps=registry.call_tool)
    monkeypatch.setattr(registry, "call_tool", dispatch)
    result = build_graph().invoke({"customer_id": "KH01", "user_text": "Tạo phiếu hỗ trợ"}, CONFIG)
    (ticket,) = storage.read_json("phieu_ho_tro.json")
    assert ticket["ticket_id"] in result["answer"]
    assert result["error_message"] == LOOP_DETECTED
    dispatch.assert_called_once()


def test_service_failure_after_ticket_preserves_receipt(monkeypatch):
    classify.structured.return_value = '{"intent":"tao_ticket","order_id":null,"phone":null}'
    model = Mock(side_effect=[request(TICKET), LLMError("private_detail")])
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    monkeypatch.setattr(memory, "remember", Mock())
    result = build_graph().invoke({"customer_id": "KH01", "user_text": "Tạo phiếu hỗ trợ"}, CONFIG)
    (ticket,) = storage.read_json("phieu_ho_tro.json")
    assert ticket["ticket_id"] in result["answer"]
    assert "mở phiếu" not in result["answer"] and "private_detail" not in result["answer"]
    assert result["fallback_reason"] == "service_error" and result["needs_handoff"]
    assert result["messages"][-1] == answer(result["answer"])
    memory.remember.assert_not_called()


def test_write_permissions_and_blocked_request():
    refund = call("refund", "execute_refund", {"approval": {"approved": True}})
    before = storage.read_json("don_hang.json")
    for state in ({"intent": "tao_ticket", "customer_id": "KH02"},
                  {"intent": "tra_don", "customer_id": "KH01"}):
        result = run_tools({**state, "messages": [request(TICKET, refund)]})
        assert all(not event["ok"] for event in result["audit_events"])
        assert result["audit_events"][-1]["error"] == "not_approved"
    assert run_tools({"blocked": True, "messages": [request(TICKET)]}) == {}
    assert storage.read_json("phieu_ho_tro.json") == []
    assert storage.read_json("hoan_tien.json") == []
    assert storage.read_json("don_hang.json") == before


def test_budget_stops_distinct_calls(monkeypatch):
    calls = [
        request(call(str(n), "lookup_order", {"order_id": f"GS-{1001 + n}"}))
        for n in range(tool_agent.MAX_AGENT_STEPS)
    ]
    model = Mock(side_effect=calls)
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    result = build_graph().invoke({"user_text": "Tra đơn"}, CONFIG)
    assert result["answer"] == tool_agent.BUDGET_EXHAUSTED
    assert result["fallback_reason"] == "step_budget" and result["needs_handoff"]
    assert result["steps_left"] == 0
    assert result["audit_trace"]["tool_calls"] == result["audit_events"]
    assert len(result["audit_events"]) == tool_agent.MAX_AGENT_STEPS - 1
