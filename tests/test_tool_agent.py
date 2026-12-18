"""Kiểm tra TV1-08 qua SDK giả lập, node và graph."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from openai.types.chat import ChatCompletionMessage

from src import llm_client
from src.graph import build_graph
from src.nodes import classify
from src.nodes.tool_agent import BUDGET_EXHAUSTED, MAX_AGENT_STEPS, tool_agent
from src.tools.registry import model_tool_schemas

QUESTION = "Kiểm tra đơn GS-1001"
CALL = {
    "id": "call_01",
    "type": "function",
    "function": {"name": "lookup_order", "arguments": '{"order_id":"GS-1001"}'},
}


def reply(content=None, calls=None):
    message = ChatCompletionMessage(role="assistant", content=content, tool_calls=calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


@pytest.fixture
def create(monkeypatch):
    client = Mock()
    monkeypatch.setattr(llm_client, "settings", lambda: (client, "offline", "json_schema"))
    return client.chat.completions.create


@pytest.mark.parametrize("steps", [0, -1])
def test_exhausted_budget_skips_model(create, steps):
    result = tool_agent({"user_text": QUESTION, "steps_left": steps})
    create.assert_not_called()
    assert result["steps_left"] == 0
    assert result["answer"] == result["error_message"] == BUDGET_EXHAUSTED


def test_model_can_finish_on_last_step_but_cannot_request_another_tool(create):
    create.side_effect = [reply("Bạn cho xin mã đơn."), reply(calls=[CALL])]
    state = {"user_text": QUESTION, "steps_left": 1}
    assert tool_agent(state)["answer"] == "Bạn cho xin mã đơn."
    stopped = tool_agent(state)
    assert stopped["steps_left"] == 0
    assert stopped["answer"] == BUDGET_EXHAUSTED
    assert "tool_calls" not in stopped["messages"][-1]


def test_agent_keeps_tool_protocol_and_appends_only_new_messages(create):
    create.side_effect = [reply(calls=[CALL]), reply("Đơn đang giao.")]
    first = tool_agent({"user_text": QUESTION, "memory_context": "Khách thích tai nghe."})
    request = create.call_args.kwargs
    assert request["tools"] == model_tool_schemas()
    assert "execute_refund" not in {t["function"]["name"] for t in request["tools"]}
    assert "response_format" not in request
    assert request["messages"][-2]["content"] == "Khách thích tai nghe."
    assert first["messages"][-1]["tool_calls"] == [CALL]
    assert first["answer"] == ""
    history = [*first["messages"], {
        "role": "tool", "tool_call_id": CALL["id"], "content": '{"ok":true,"data":"đang giao"}',
    }]
    result = tool_agent({**first, "messages": history, "user_text": QUESTION})
    assert create.call_args.kwargs["messages"][-3:] == history
    assert result["messages"] == [{"role": "assistant", "content": "Đơn đang giao."}]
    assert result["steps_left"] == MAX_AGENT_STEPS - 2


@pytest.mark.parametrize("calls", [
    [CALL, CALL],
    [{**CALL, "function": {"name": "execute_refund", "arguments": "{}"}}],
])
def test_invalid_tool_requests_stop_without_dispatch(create, calls):
    create.return_value = reply(calls=calls)
    result = tool_agent({"user_text": QUESTION})
    assert result["error_message"]
    assert "tool_calls" not in result["messages"][-1]


def test_graph_resets_budget_and_does_not_replay_previous_calls(create, monkeypatch):
    intents = ["tra_don", "kiem_ton", "tao_ticket"]
    monkeypatch.setattr(classify, "structured", Mock(side_effect=[
        json.dumps({"intent": intent, "order_id": None, "phone": None}) for intent in intents
    ]))
    create.side_effect = [
        reply(calls=[CALL]), reply("Đơn đang chờ xác nhận."),
        reply("Bạn cần mẫu nào?"), reply("Bạn mô tả sự cố nhé."),
    ]
    graph = build_graph()
    config = {"configurable": {"thread_id": "test08"}}
    for text, steps in ((QUESTION, 2), ("Còn chuột không?", 1), ("Mở phiếu hỗ trợ", 1)):
        result = graph.invoke({"user_text": text}, config=config)
        assert result["steps_left"] == MAX_AGENT_STEPS - steps
        sent = create.call_args_list[-steps].kwargs["messages"]
        assert sent[-1]["content"] == text
        assert all("tool_calls" not in message for message in sent)
    assert result["answer"] == "Bạn mô tả sự cố nhé."


def test_existing_text_and_structured_clients_keep_response_format(create):
    create.side_effect = [reply("OK"), reply("{}")]
    messages = [{"role": "user", "content": "test"}]
    assert llm_client.chat(messages) == "OK"
    assert "tools" not in create.call_args.kwargs
    assert llm_client.structured(messages, {"type": "object"}) == "{}"
    assert create.call_args.kwargs["response_format"]["type"] == "json_schema"
