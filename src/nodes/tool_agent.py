"""Một bước điều phối tool. Node thực thi đọc tool_calls từ tin nhắn cuối."""

import json

from openai.types.chat import ChatCompletionMessageParam

from src.domain.config import SHOP_NAME, SYSTEM_PROMPT
from src.llm_client import LLMError, chat_with_tools
from src.state import HelpdeskState
from src.tools.registry import model_tool_schemas

# Mỗi bước là một lần hỏi model, kể cả bước tổng hợp câu trả lời cuối.
MAX_AGENT_STEPS = 5
BUDGET_EXHAUSTED = (
    f"{SHOP_NAME} đã dùng hết số bước xử lý của lượt này nên chưa thể hoàn tất yêu cầu. "
    "Bạn có thể gửi lại một yêu cầu cụ thể hơn hoặc nhờ nhân viên hỗ trợ."
)


def _stop(reason: str, steps_left: int) -> HelpdeskState:
    return {
        "steps_left": steps_left,
        "answer": reason,
        "error_message": reason,
        "messages": [{"role": "assistant", "content": reason}],
    }


def tool_agent(state: HelpdeskState) -> HelpdeskState:
    """Trả yêu cầu gọi tool hoặc câu trả lời. Chỉ nối thêm tin nhắn mới vào state."""
    remaining = state.get("steps_left", MAX_AGENT_STEPS)
    if remaining <= 0:
        return _stop(BUDGET_EXHAUSTED, 0)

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
    except LLMError:
        return _stop(f"{SHOP_NAME} chưa thể xử lý yêu cầu do lỗi dịch vụ. Bạn thử lại sau nhé.", remaining)

    calls = reply.get("tool_calls", [])
    if calls:
        # Không gửi thêm yêu cầu khi đã hết bước để đọc kết quả của tool.
        if remaining == 0:
            return _stop(BUDGET_EXHAUSTED, 0)
        allowed = {tool["function"]["name"] for tool in tools}
        if any(call["function"]["name"] not in allowed for call in calls):
            return _stop(f"{SHOP_NAME} đã dừng vì công cụ được yêu cầu nằm ngoài quyền cho phép.", remaining)

    return {
        "steps_left": remaining,
        "messages": [*new_messages, reply],
        "answer": "" if calls else reply["content"].strip(),
        "error_message": None,
    }
