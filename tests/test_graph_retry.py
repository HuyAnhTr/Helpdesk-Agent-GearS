"""TV1-14: chạy StateGraph thật với phản hồi LLM giả lập, không truy cập mạng."""

import json
import shutil
from unittest.mock import Mock

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from openai import OpenAI

from src import graph, llm_client, memory
from src.llm_client import TransientLLMError
from src.nodes import classify, rag_policy, refund, tool_agent
from src.tools import registry, storage

CONFIG = {"configurable": {"thread_id": "demo14"}}


@pytest.fixture
def agent(tmp_path, monkeypatch):
    copy = tmp_path / "data"
    shutil.copytree(storage.DATA_DIR, copy)
    monkeypatch.setattr(storage, "DATA_DIR", copy)
    storage.reset_eval_state()
    monkeypatch.setattr(memory, "structured", Mock(return_value='{"facts":[]}'))
    monkeypatch.setattr(registry, "call_tool", Mock(wraps=registry.call_tool))
    fast = graph.LLM_RETRY._replace(initial_interval=0.001, jitter=False)
    monkeypatch.setattr(graph, "LLM_RETRY", fast)
    return graph.build_graph()


def test_topology_and_mermaid(agent):
    assert isinstance(agent.checkpointer, InMemorySaver)
    assert graph.draw_mermaid() == agent.get_graph().draw_mermaid()
    edges = {(edge.source, edge.target) for edge in agent.get_graph().edges}
    assert {src for src, dst in edges if dst == "__end__"} == {"audit_log"}
    assert {src for src, dst in edges if dst == "refund_execute"} == {"refund_approval"}
    assert ("rag_policy", "verify_citations") in edges
    assert ("run_tools", "tool_agent") in edges


@pytest.mark.parametrize("status, attempts", [
    ("timeout", 3), ("network", 3), (408, 3), (429, 3), (503, 3), (401, 1), (400, 1),
    ("insufficient_quota", 1),
])
def test_sdk_and_graph_share_one_retry_budget(agent, monkeypatch, status, attempts, runs_dir):
    def fail(request):
        if status == "timeout":
            raise httpx.ReadTimeout("private_detail", request=request)
        if status == "network":
            raise httpx.ConnectError("private_detail", request=request)
        if status == "insufficient_quota":
            return httpx.Response(429, json={"error": {"code": status, "message": "private_detail"}})
        return httpx.Response(status, json={"error": {"message": "private_detail"}})

    handler = Mock(side_effect=fail)
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        def settings(max_retries):
            return OpenAI(
                api_key="offline", base_url="https://offline.invalid/v1",
                http_client=http, max_retries=max_retries,
            ), "offline", "json_schema"

        monkeypatch.setattr(llm_client, "_settings", settings)
        result = agent.invoke({"user_text": "Kiểm tra đơn"}, CONFIG)
        assert llm_client.settings()[0].max_retries == llm_client.MAX_RETRIES
    assert handler.call_count == attempts
    assert result["fallback_reason"] == "service_error" and not result["schema_error"]
    assert "private_detail" not in result["answer"]
    (path,) = runs_dir.glob("*.jsonl")
    assert "private_detail" not in path.read_text(encoding="utf-8")


def test_schema_correction_never_restarts_after_network_error(agent, monkeypatch):
    model = Mock(side_effect=["{}", "{}", TransientLLMError("timeout")])
    monkeypatch.setattr(classify, "structured", model)
    result = agent.invoke({"user_text": "Tra đơn"}, CONFIG)
    assert model.call_count == 3
    assert "ValidationError" in model.call_args.args[0][0]["content"]
    assert result["fallback_reason"] == "service_error"


def test_transient_rag_and_memory_errors_preserve_verified_answer(agent, monkeypatch):
    intent = '{"intent":"hoi_chinh_sach","order_id":null,"phone":null}'
    monkeypatch.setattr(classify, "structured", Mock(return_value=intent))
    answer = "Đổi ý trong 7 ngày [doc#3]"
    chat = Mock(side_effect=[TransientLLMError("timeout"), answer])
    monkeypatch.setattr(rag_policy, "chat", chat)
    memory.structured.side_effect = TransientLLMError("timeout")
    result = agent.invoke({"user_text": "Còn nguyên seal, đổi ý trong bao lâu?", "customer_id": "KH01"}, CONFIG)
    assert result["citation_ok"] and result["answer"] == answer
    assert chat.call_count == 2 and memory.structured.call_count == 3
    assert classify.structured.call_count == 1 and result["audit_trace"]["tool_calls"] == []


def test_agent_retry_after_ticket_never_replays_write(agent, monkeypatch):
    intent = '{"intent":"tao_ticket","order_id":null,"phone":null}'
    monkeypatch.setattr(classify, "structured", Mock(return_value=intent))
    request = {"role": "assistant", "content": None, "tool_calls": [{
        "id": "write", "type": "function",
        "function": {"name": "create_ticket", "arguments": '{"customer_id":"KH01","issue":"Lỗi kết nối"}'},
    }]}
    chat = Mock(side_effect=[request, TransientLLMError("timeout"), {"role": "assistant", "content": "Đã mở phiếu."}])
    monkeypatch.setattr(tool_agent, "chat_with_tools", chat)
    result = agent.invoke({"user_text": "Tạo phiếu hỗ trợ", "customer_id": "KH01"}, CONFIG)
    assert result["answer"] == "Đã mở phiếu." and chat.call_count == 3
    assert result["steps_left"] == tool_agent.MAX_AGENT_STEPS - 2
    registry.call_tool.assert_called_once()
    assert len(storage.read_json("phieu_ho_tro.json")) == 1
    assert [c["tool"] for c in result["audit_trace"]["tool_calls"]] == ["create_ticket"]


def test_retry_refund_extraction_keeps_one_lookup_and_one_execution(agent, monkeypatch, runs_dir):
    intent = '{"intent":"hoan_tien_doi_tra","order_id":"GS-1005","phone":null}'
    monkeypatch.setattr(classify, "structured", Mock(return_value=intent))
    details = json.dumps({
        "requested_action": "refund", "reason": "loi_nha_san_xuat",
        "seal_status": None, "item_used": None,
    })
    model = Mock(side_effect=[TransientLLMError("timeout"), details])
    monkeypatch.setattr(refund, "structured", model)
    waiting = agent.invoke({"user_text": "Hoàn đơn GS-1005 bị lỗi", "customer_id": "KH04"}, CONFIG)
    assert waiting.get("__interrupt__"), waiting["answer"]
    assert not list(runs_dir.glob("*.jsonl"))
    result = agent.invoke(Command(resume={"approved": True, "approved_by": "NV01"}), CONFIG)
    expected = ["lookup_order", "check_refund", "execute_refund"]
    assert [call.args[0] for call in registry.call_tool.call_args_list] == expected
    assert [e["tool"] for e in result["audit_trace"]["tool_calls"]] == expected
    assert result["run_id"] == waiting["run_id"] and model.call_count == 2
    assert len(storage.read_json("hoan_tien.json")) == 1
