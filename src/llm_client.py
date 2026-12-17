"""Client đồng bộ cho API Chat Completions tương thích OpenAI."""

import json
from functools import lru_cache
from os import environ
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, OpenAIError
from openai.types.chat import ChatCompletionMessageParam
from openai.types.chat.completion_create_params import ResponseFormat

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 2


class LLMError(RuntimeError):
    """Lỗi client có thông báo phù hợp để ghi log."""


@lru_cache(maxsize=1)
def settings() -> tuple[OpenAI, str, str]:
    """Đọc cấu hình khi gọi lần đầu và tái sử dụng client HTTP."""
    try:
        file_values = dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False)
    except (OSError, UnicodeError):
        pass
    else:
        return _create_client(file_values)
    raise LLMError("Không đọc được .env của GearS. Kiểm tra quyền đọc và mã hóa UTF-8.")


def _create_client(file_values: dict[str, str | None]) -> tuple[OpenAI, str, str]:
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
            max_retries=MAX_RETRIES,
        )
    except (OpenAIError, ValueError):
        pass
    else:
        return client, values["LLM_MODEL"], mode
    raise LLMError("Không khởi tạo được LLM client. Kiểm tra cấu hình kết nối.")


def _safe_api_error(error: OpenAIError) -> LLMError:
    if isinstance(error, APITimeoutError):
        return LLMError("Gọi LLM quá thời gian chờ.")
    if isinstance(error, APIConnectionError):
        return LLMError("Không kết nối được LLM. Kiểm tra mạng và LLM_BASE_URL.")
    if isinstance(error, APIStatusError):
        status = error.status_code
        if status in (401, 403):
            return LLMError(f"LLM từ chối quyền truy cập (HTTP {status}). Kiểm tra key và quyền model.")
        if status == 404:
            return LLMError("Không tìm thấy endpoint hoặc model LLM (HTTP 404).")
        if status == 429:
            return LLMError("LLM đang giới hạn lượt gọi (HTTP 429). Kiểm tra hạn mức và thử lại sau.")
        if status in (400, 422):
            return LLMError(f"LLM từ chối yêu cầu (HTTP {status}). Kiểm tra model và LLM_FORMAT.")
        if 500 <= status <= 599:
            return LLMError(f"Dịch vụ LLM gặp lỗi (HTTP {status}). Thử lại sau.")
        return LLMError(f"Gọi LLM thất bại (HTTP {status}).")
    return LLMError("SDK không xử lý được yêu cầu hoặc phản hồi LLM.")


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

    try:
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            **({"response_format": response_format} if response_format is not None else {}),
        )
    except OpenAIError as error:
        safe_error = _safe_api_error(error)
    except (json.JSONDecodeError, UnicodeDecodeError):
        safe_error = LLMError("Không đọc được phản hồi LLM. Kiểm tra endpoint Chat Completions.")
    else:
        choices = getattr(response, "choices", None)
        if not isinstance(choices, list) or not choices:
            raise LLMError("LLM không trả lựa chọn nào.")

        content = getattr(getattr(choices[0], "message", None), "content", None)
        if not isinstance(content, str) or not content.strip():
            raise LLMError("LLM không trả nội dung văn bản.")
        return content

    raise safe_error


def structured(messages: list[ChatCompletionMessageParam], schema: dict) -> str:
    """Yêu cầu JSON theo schema và trả văn bản để caller kiểm tra bằng Pydantic."""
    return chat(messages, schema=schema)
