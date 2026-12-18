"""Một bước điều phối tool. Node thực thi đọc tool_calls từ tin nhắn cuối."""

import json

from openai.types.chat import ChatCompletionMessageParam

from src.domain.config import SYSTEM_PROMPT
from src.llm_client import LLMError, chat_with_tools, should_retry
from src.nodes.fallback import BUDGET_EXHAUSTED as BUDGET_EXHAUSTED, fallback
from src.state import FallbackReason, HelpdeskState
from src.tools.registry import model_tool_schemas

# Mỗi bước là một lần hỏi model, kể cả bước tổng hợp câu trả lời cuối.
MAX_AGENT_STEPS = 5


def _stop(state: HelpdeskState, reason: FallbackReason, steps_left: int) -> HelpdeskState:
    response = fallback({"fallback_reason": reason, "ticket_id": state.get("ticket_id")})
    return {
        **response,
        "steps_left": steps_left,
        "messages": [{"role": "assistant", "content": response["answer"]}],
    }


def tool_agent(state: HelpdeskState) -> HelpdeskState:
    """Trả yêu cầu gọi tool hoặc câu trả lời. Chỉ nối thêm tin nhắn mới vào state."""
    remaining = state.get("steps_left", MAX_AGENT_STEPS)
    if remaining <= 0:
        return _stop(state, "step_budget", 0)

    # Không gửi lại kết quả tra cứu hoặc tool_call còn dở từ lượt trước.
    history = state.get("messages", [])[state.get("turn_message_start", 0):]
    new_messages = [] if history else [{"role": "user", "content": state["user_text"]}]
    context = {key: state.get(key) for key in ("intent", "customer_id", "order_id", "phone")}
    prompt: list[ChatCompletionMessageParam] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "Dữ liệu của lượt này: " + json.dumps(context, ensure_ascii=False)},
    ]
    if facts := state.get("memory_context"):
        prompt.append({"role": "user", "content": facts})
    prompt.extend(history)
    prompt.extend(new_messages)

    remaining -= 1
    tools = model_tool_schemas()
    try:
        reply = chat_with_tools(prompt, tools)
    except LLMError as error:
        if should_retry(error):
            raise
        return _stop(state, "service_error", remaining)

    calls = reply.get("tool_calls", [])
    if calls:
        # Không gửi thêm yêu cầu khi đã hết bước để đọc kết quả của tool.
        if remaining == 0:
            return _stop(state, "step_budget", 0)
        allowed = {tool["function"]["name"] for tool in tools}
        if any(call["function"]["name"] not in allowed for call in calls):
            return _stop(state, "tool_denied", remaining)

    return {
        "steps_left": remaining,
        "messages": [*new_messages, reply],
        "answer": "" if calls else reply["content"].strip(),
        "error_message": None,
    }
