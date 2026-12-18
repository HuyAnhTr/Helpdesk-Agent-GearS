"""Kiểm tra đúng các kênh StateGraph bằng LLM giả và kho JSON tạm."""

import json
from unittest.mock import Mock

import pytest

from src import memory
from src.graph import build_graph
from src.llm_client import LLMError
from src.nodes import classify, rag_policy, tool_agent
from src.tools import storage

QUESTION = "Còn nguyên seal, đổi ý trong bao lâu?"
FACT = "Khách ưu tiên chuột không dây."
POLICY = '{"intent":"hoi_chinh_sach","order_id":null,"phone":null}'
STOCK = '{"intent":"kiem_ton","order_id":null,"phone":null}'
ANSWER = "- Đổi ý trong 7 ngày [doc#3]"


@pytest.fixture
def graph(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    storage.write_json("khach_hang.json", [{"customer_id": "KH01"}, {"customer_id": "KH02"}])
    storage.write_json(memory.FACTS_STORE, [])
    monkeypatch.setattr(classify, "structured", Mock(return_value=POLICY))
    monkeypatch.setattr(memory, "structured", Mock(return_value='{"facts":[]}'))
    monkeypatch.setattr(rag_policy, "chat", Mock(return_value=ANSWER))
    monkeypatch.setattr(tool_agent, "chat_with_tools", Mock(return_value={
        "role": "assistant", "content": "Bạn muốn kiểm tra mẫu chuột nào?",
    }))
    return build_graph()


def invoke(graph, session="demo02", customer="KH01", text=QUESTION, blocked=False):
    return graph.invoke(
        {"customer_id": customer, "user_text": text, "blocked": blocked},
        config={"configurable": {"thread_id": session}},
    )


def test_citation_uses_current_retrieval_only(graph):
    first = invoke(graph)
    assert first["retrieved_chunks"][0]["doc_id"] == "doc#3"
    assert first["citation_ok"] is True
    assert first["answer"] == ANSWER

    # Model lặp lại [doc#3] của lượt trước dù đã chuyển sang chính sách khác.
    second = invoke(graph, text="Phí vận chuyển")
    assert second["retrieved_chunks"]
    assert "doc#3" not in {chunk["doc_id"] for chunk in second["retrieved_chunks"]}
    assert second["citation_ok"] is False
    assert second["answer"] == rag_policy.NO_EVIDENCE_ANSWER

    classify.structured.return_value = STOCK
    third = invoke(graph, text="Còn chuột không dây không?")
    assert third["retrieved_chunks"] == []
    assert third["citation_ok"] is None
    assert third["answer"] == "Bạn muốn kiểm tra mẫu chuột nào?"


def test_memory_source_and_prompt_across_sessions(graph):
    assert invoke(graph)["turn"] == 1
    classify.structured.return_value = STOCK
    memory.structured.return_value = json.dumps({"facts": [FACT]})
    text = "Mình ưu tiên chuột không dây, còn hàng không?"
    second = invoke(graph, text=text)
    assert second["turn"] == 2
    assert second["memory_context"] == ""
    assert memory.structured.call_args.args[0][-1]["content"] == text
    (fact,) = memory.load_facts("KH01")
    assert fact["source"] == "demo02/turn-2"

    classify.structured.return_value = POLICY
    memory.structured.return_value = '{"facts":[]}'
    returning = invoke(graph, session="demo03")
    assert returning["turn"] == 1
    context = returning["memory_context"]
    assert FACT in context and fact["date"] in context and fact["source"] in context
    assert memory.structured.call_args.args[0][-1]["content"] == QUESTION
    for call in (classify.structured, rag_policy.chat):
        messages = call.call_args.args[0]
        assert {"role": "user", "content": context} in messages
        assert QUESTION in messages[-1]["content"]

    for customer in ("KH02", None):
        assert invoke(graph, session="demo03", customer=customer)["memory_context"] == ""
        assert FACT not in str(rag_policy.chat.call_args)


def test_blocked_invalid_and_anonymous_turns_skip_memory(graph):
    assert invoke(graph, blocked=True)["blocked"]
    classify.structured.assert_not_called()
    invoke(graph, customer=None)
    classify.structured.return_value = "{}"
    assert invoke(graph)["schema_error"]
    memory.structured.assert_not_called()
    assert storage.read_json(memory.FACTS_STORE) == []


def test_extraction_failure_preserves_verified_answer(graph):
    memory.structured.side_effect = LLMError("Timeout")
    result = invoke(graph)
    assert result["answer"] == ANSWER
    assert result["citation_ok"] is True
    assert memory.load_facts("KH01") == []
