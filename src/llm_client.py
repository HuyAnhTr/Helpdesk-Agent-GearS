"""Client đồng bộ cho API Chat Completions tương thích OpenAI."""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from os import environ
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, OpenAIError
from openai.types.chat import ChatCompletionMessage, ChatCompletionMessageParam
from openai.types.chat.completion_create_params import ResponseFormat

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 2


class LLMError(RuntimeError):
    """Lỗi client có thông báo phù hợp để ghi log."""


class TransientLLMError(LLMError):
    """Lỗi kết nối, hết thời gian chờ hoặc dịch vụ tạm thời không sẵn sàng."""


# None khi gọi SDK độc lập. Mỗi lượt chạy graph có ngữ cảnh riêng.
_graph_retries_left = ContextVar[int | None]("graph_retries_left", default=None)


@contextmanager
def retry_scope(retries_left: int | None):
    """Chỉ một tầng chịu trách nhiệm thử lại cho mỗi yêu cầu."""
    token = _graph_retries_left.set(retries_left)
    try:
        yield
    finally:
        _graph_retries_left.reset(token)


def should_retry(error: Exception) -> bool:
    return isinstance(error, TransientLLMError) and (_graph_retries_left.get() or 0) > 0


def settings() -> tuple[OpenAI, str, str]:
    return _settings(MAX_RETRIES if _graph_retries_left.get() is None else 0)


@lru_cache(maxsize=2)
def _settings(max_retries: int) -> tuple[OpenAI, str, str]:
    """Đọc cấu hình khi gọi lần đầu và tái sử dụng client HTTP."""
    try:
        file_values = dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False)
    except (OSError, UnicodeError):
        pass
    else:
        return _create_client(file_values, max_retries)
    raise LLMError("Không đọc được .env của GearS. Kiểm tra quyền đọc và mã hóa UTF-8.")


def _create_client(
    file_values: dict[str, str | None], max_retries: int = MAX_RETRIES,
) -> tuple[OpenAI, str, str]:
    required = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL")
    values = {name: (environ.get(name, file_values.get(name)) or "").strip() for name in required}
    missing = [name for name in required if not values[name]]
    if missing:
        raise LLMError("Thiếu cấu hình LLM trong .env hoặc môi trường. Điền " + ", ".join(missing) + ".")

    mode = (environ.get("LLM_FORMAT", file_values.get("LLM_FORMAT")) or "").strip()
    mode = mode or "json_schema"
    if mode not in {"json_schema", "json_object", "text"}:
        raise LLMError("LLM_FORMAT phải là json_schema, json_object hoặc text.")

    try:
        endpoint = urlsplit(values["LLM_BASE_URL"])
        port = endpoint.port
    except ValueError:
        endpoint = None
        port = None
    if (
        endpoint is None
        or endpoint.scheme not in {"https", "http"}
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.query
        or endpoint.fragment
        or port == 0
    ):
        raise LLMError("LLM_BASE_URL phải là URL gốc HTTP(S), ví dụ https://api.openai.com/v1.")

    try:
        client = OpenAI(
            api_key=values["LLM_API_KEY"],
            base_url=values["LLM_BASE_URL"],
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=max_retries,
        )
    except (OpenAIError, ValueError):
        pass
    else:
        return client, values["LLM_MODEL"], mode
    raise LLMError("Không khởi tạo được LLM client. Kiểm tra cấu hình kết nối.")


def _safe_api_error(error: OpenAIError) -> LLMError:
    if isinstance(error, APITimeoutError):
        return TransientLLMError("Gọi LLM quá thời gian chờ.")
    if isinstance(error, APIConnectionError):
        return TransientLLMError("Không kết nối được LLM. Kiểm tra mạng và LLM_BASE_URL.")
    if isinstance(error, APIStatusError):
        status = error.status_code
        if status in (401, 403):
            return LLMError(f"LLM từ chối quyền truy cập (HTTP {status}). Kiểm tra key và quyền model.")
        if status == 404:
            return LLMError("Không tìm thấy endpoint hoặc model LLM (HTTP 404).")
        if status == 408:
            return TransientLLMError("Gọi LLM quá thời gian chờ (HTTP 408).")
        if status == 429:
            if error.code == "insufficient_quota":
                return LLMError("Tài khoản LLM đã hết hạn mức. Kiểm tra hạn mức sử dụng.")
            return TransientLLMError("LLM đang giới hạn lượt gọi (HTTP 429). Kiểm tra hạn mức và thử lại sau.")
        if status in (400, 422):
            return LLMError(f"LLM từ chối yêu cầu (HTTP {status}). Kiểm tra model và LLM_FORMAT.")
        if 500 <= status <= 599:
            return TransientLLMError(f"Dịch vụ LLM gặp lỗi (HTTP {status}). Thử lại sau.")
        return LLMError(f"Gọi LLM thất bại (HTTP {status}).")
    return LLMError("SDK không xử lý được yêu cầu hoặc phản hồi LLM.")


def _request(
    client: OpenAI,
    model: str,
    messages: list[ChatCompletionMessageParam],
    **options,
) -> ChatCompletionMessage:
    try:
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            **options,
        )
    except OpenAIError as error:
        safe_error = _safe_api_error(error)
    except (json.JSONDecodeError, UnicodeDecodeError):
        safe_error = LLMError("Không đọc được phản hồi LLM. Kiểm tra endpoint Chat Completions.")
    else:
        choices = getattr(response, "choices", None)
        if not isinstance(choices, list) or not choices:
            raise LLMError("LLM không trả lựa chọn nào.")

        choice = choices[0]
        if "tools" in options and getattr(choice, "finish_reason", None) in ("length", "content_filter"):
            raise LLMError("LLM trả phản hồi chưa hoàn chỉnh.")
        message = getattr(choice, "message", None)
        if message is None:
            raise LLMError("LLM không trả tin nhắn.")
        return message

    raise safe_error


def _text(message: ChatCompletionMessage) -> str:
    content = getattr(message, "content", None)
    if not isinstance(content, str) or not content.strip():
        raise LLMError("LLM không trả nội dung văn bản.")
    return content


def chat(
    messages: list[ChatCompletionMessageParam],
    *,
    schema: dict | None = None,
) -> str:
    """Gọi LLM và trả nội dung văn bản từ câu trả lời đầu tiên."""
    client, model, mode = settings()
    response_format: ResponseFormat | None = None
    if schema is not None:
        if mode == "json_schema":
            response_format = {
                "type": "json_schema",
                "json_schema": {"name": "gears_response", "strict": True, "schema": schema},
            }
        else:
            instruction: ChatCompletionMessageParam = {
                "role": "system",
                "content": (
                    "Chỉ trả về một đối tượng JSON phù hợp với schema sau. "
                    "Trả JSON trực tiếp, không dùng khối mã Markdown.\n"
                    + json.dumps(schema, ensure_ascii=False)
                ),
            }
            messages = [instruction, *messages]
            if mode == "json_object":
                response_format = {"type": "json_object"}

    options = {"response_format": response_format} if response_format is not None else {}
    return _text(_request(client, model, messages, **options))


def chat_with_tools(messages: list[ChatCompletionMessageParam], tools: list[dict]) -> dict:
    """Giữ nguyên ID và chuỗi arguments để ghép phản hồi tool ở bước tiếp theo."""
    client, model, _ = settings()
    message = _request(client, model, messages, tools=tools)
    if not getattr(message, "tool_calls", None):
        return {"role": "assistant", "content": _text(message)}

    calls = []
    seen_ids = set()
    for call in message.tool_calls:
        call_id = getattr(call, "id", None)
        function = getattr(call, "function", None)
        name = getattr(function, "name", None)
        arguments = getattr(function, "arguments", None)
        if (
            getattr(call, "type", None) != "function"
            or not isinstance(call_id, str)
            or not call_id.strip()
            or call_id in seen_ids
            or not isinstance(name, str)
            or not name
            or not isinstance(arguments, str)
        ):
            raise LLMError("LLM trả yêu cầu gọi công cụ sai định dạng.")
        seen_ids.add(call_id)
        calls.append({
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": arguments},
        })
    return {"role": "assistant", "content": getattr(message, "content", None), "tool_calls": calls}


def structured(messages: list[ChatCompletionMessageParam], schema: dict) -> str:
    """Yêu cầu JSON theo schema và trả văn bản để caller kiểm tra bằng Pydantic."""
    return chat(messages, schema=schema)
