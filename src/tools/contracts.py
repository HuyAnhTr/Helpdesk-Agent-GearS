"""Tool Contract dùng chung cho mọi tool GearS (TV23-10).

Model chỉ đọc bốn thành phần của một tool: tên, mô tả, tham số có kiểu và ví dụ dùng.
Harness đọc thêm hai trường: mức tác dụng phụ 0-3 và cờ bắt buộc nhân viên duyệt.
Mọi tool trả kết quả qua ok() hoặc fail() để có cùng một hình dạng phản hồi.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, get_args

ErrorCode = Literal[
    "invalid_input",
    "not_found",
    "not_approved",
    "not_eligible",
    "already_refunded",
    "storage_error",
]
ERROR_CODES: frozenset[str] = frozenset(get_args(ErrorCode))

SIDE_EFFECT_LABELS: dict[int, str] = {
    0: "Mức 0: chỉ đọc dữ liệu tĩnh, không ghi gì.",
    1: "Mức 1: chỉ đọc dữ liệu nghiệp vụ, không ghi gì.",
    2: "Mức 2: ghi dữ liệu, có thể hoàn tác.",
    3: "Mức 3: ghi dữ liệu có hậu quả, bắt buộc nhân viên duyệt trước khi chạy.",
}

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


@dataclass(frozen=True)
class ToolContract:
    """Khai báo một tool. Tạo sai thì báo lỗi ngay lúc nạp module."""

    name: str
    description: str
    parameters: dict[str, Any]
    examples: tuple[str, ...]
    side_effect_level: int
    requires_human_approval: bool = False

    def __post_init__(self) -> None:
        if not _NAME_PATTERN.match(self.name):
            raise ValueError(f"Tên tool không hợp lệ: {self.name!r}")
        if not self.description.strip():
            raise ValueError(f"{self.name}: thiếu mô tả")
        if self.parameters.get("type") != "object":
            raise ValueError(f"{self.name}: parameters phải là JSON Schema kiểu object")
        if not self.examples:
            raise ValueError(f"{self.name}: cần ít nhất một ví dụ dùng")
        if self.side_effect_level not in SIDE_EFFECT_LABELS:
            raise ValueError(f"{self.name}: mức tác dụng phụ phải từ 0 đến 3")
        if self.side_effect_level == 3 and not self.requires_human_approval:
            raise ValueError(f"{self.name}: tool mức 3 bắt buộc requires_human_approval=True")

    def full_description(self) -> str:
        """Mô tả model thật sự đọc: mô tả gốc, mức tác dụng phụ và các ví dụ."""
        lines = [self.description.strip(), SIDE_EFFECT_LABELS[self.side_effect_level]]
        lines += [f"Ví dụ: {example}" for example in self.examples]
        return "\n".join(lines)

    def to_llm_schema(self) -> dict[str, Any]:
        """Khai báo tool theo định dạng function calling của SDK OpenAI-compatible."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.full_description(),
                "parameters": self.parameters,
            },
        }


def ok(data: dict[str, Any]) -> dict[str, Any]:
    """Phản hồi thành công: {"ok": true, "data": ...}."""
    return {"ok": True, "data": data}


def fail(error: ErrorCode, hint: str) -> dict[str, Any]:
    """Phản hồi lỗi: đúng ba khóa ok, error, hint. hint nói bước tiếp theo bằng tiếng Việt."""
    if error not in ERROR_CODES:
        raise ValueError(f"Mã lỗi ngoài hợp đồng: {error!r}")
    if not hint.strip():
        raise ValueError("hint không được rỗng")
    return {"ok": False, "error": error, "hint": hint.strip()}