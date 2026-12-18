"""Trace JSONL cho một lượt GearS đã kết thúc, theo mục 6 của hợp đồng."""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter_ns
from typing import get_args
from uuid import uuid4

from src.schemas import Intent
from src.state import HelpdeskState
from src.tools.contracts import ERROR_CODES
from src.tools.registry import side_effect_level

RUNS_DIR = Path(__file__).resolve().parents[1] / "runs"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_SECRET = re.compile(
    r"(?<![a-z0-9])sk-[a-z0-9_-]{6,}|gsk_|AIza[a-z0-9_-]{12,}|gh[pousr]_|github_pat_|"
    r"eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.|bearer[\s_-]|api[_-]?key|token[=:_-]|secret[=:_-]",
    re.IGNORECASE,
)


def _identifier(value: str | None) -> str | None:
    """Loại cả mã nếu chứa bí mật, ký tự điều khiển hoặc đường dẫn."""
    if not isinstance(value, str) or not _ID.fullmatch(value):
        return None
    key = os.getenv("LLM_API_KEY")
    if (key and key in value) or _SECRET.search(value):
        return None
    return value


def new_run_id(requested: str | None) -> str:
    """Thay mã không an toàn hoặc đã có trace. Chỉ tạo tệp khi kết thúc lượt."""
    run_id = _identifier(requested)
    if run_id:
        try:
            if not (RUNS_DIR / f"trace_{run_id}.jsonl").exists():
                return run_id
        except OSError:
            # Không cản guard khi chưa truy cập được thư mục nhật ký.
            pass
    return uuid4().hex


def _tool_call(event: dict) -> dict:
    """Dựng lại từng phần tử để loại tham số, kết quả và lỗi thô."""
    tool = event["tool"]
    level = side_effect_level(tool)
    error = event.get("error")
    return {
        "tool_call_id": _identifier(event["tool_call_id"]) or "[REDACTED]",
        "tool": tool if level is not None else "[REDACTED]",
        "side_effect_level": level if level is not None else 0,
        "ok": event["ok"] is True,
        "error": error if error in ERROR_CODES else None,
        "latency_ms": max(0, int(event["latency_ms"])),
    }


def write_trace(state: HelpdeskState) -> dict:
    """Ghi đúng một dòng đã lọc. TV4 bổ sung kết quả chấm vào bản tổng hợp eval."""
    run_id = _identifier(state["run_id"])
    if not run_id:
        raise ValueError("Mã lượt không hợp lệ")
    customer_id = state.get("customer_id") or ""
    intent = state.get("intent")
    approved = state.get("approved")
    events = state.get("audit_events", [])[state["turn_audit_start"]:]
    row = {
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_id": run_id,
        "session_id": _identifier(state["session_id"]) or "[REDACTED]",
        "customer_id": customer_id if re.fullmatch(r"KH[0-9]+", customer_id) else None,
        "intent": intent if intent in get_args(Intent) else None,
        "blocked": bool(state.get("blocked")),
        "schema_error": bool(state.get("schema_error")),
        "approved": approved if isinstance(approved, bool) else None,
        "latency_ms": max(0, (perf_counter_ns() - state["turn_started_ns"]) // 1_000_000),
        "case_id": None,
        "attempt": None,
        "passed": None,
        "tool_calls": [_tool_call(event) for event in events],
    }
    line = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    with (RUNS_DIR / f"trace_{run_id}.jsonl").open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(line + "\n")
    return row
