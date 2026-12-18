"""Thực thi tuần tự các tool do model đề xuất trong một lượt."""

import json
from hashlib import sha256
from time import perf_counter_ns

from src.domain.config import SHOP_NAME
from src.state import HelpdeskState
from src.tools import registry
from src.tools.contracts import fail
from src.tools.storage import StorageError

LOOP_DETECTED = (
    f"{SHOP_NAME} đã dừng vì yêu cầu gọi công cụ bị lặp với cùng thông tin. "
    "Bạn vui lòng kiểm tra lại thông tin hoặc nhờ nhân viên hỗ trợ."
)


def _signature(name: str, arguments: dict | None) -> str:
    """Cùng tên và tham số cho cùng chữ ký dù ID, khoảng trắng JSON hay thứ tự khóa đổi."""
    payload = json.dumps([name, arguments], sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def _dispatch(state: HelpdeskState, name: str, arguments: dict | None) -> dict:
    if arguments is None:
        return fail("invalid_input", "Hãy truyền tham số bằng một đối tượng JSON hợp lệ.")
    if name == "create_ticket":
        if state.get("intent") != "tao_ticket":
            return fail("not_approved", "Chỉ mở phiếu khi khách yêu cầu tạo phiếu hỗ trợ.")
        customer = state.get("customer_id")
        if not customer or arguments.get("customer_id") != customer:
            return fail("invalid_input", "Cần đúng mã khách đã xác định trong phiên để mở phiếu.")

    try:
        # Quyền internal của bước hoàn tiền không được cấp cho model.
        return registry.call_tool(name, arguments)
    except (TypeError, ValueError):
        return fail("invalid_input", "Kiểm tra lại kiểu dữ liệu và giá trị các tham số.")
    except (OSError, StorageError):
        return fail("storage_error", "Không truy cập được dữ liệu. Nhờ nhân viên kiểm tra lại.")


def tool_event(call_id: str, name: str, result: dict, start_ns: int) -> dict:
    """Chỉ ghi metadata cho cả tool do model đề xuất và tool nội bộ của graph."""
    return {
        "tool_call_id": call_id,
        "tool": name,
        "side_effect_level": registry.side_effect_level(name),
        "ok": result["ok"],
        "error": result.get("error"),
        "latency_ms": (perf_counter_ns() - start_ns) // 1_000_000,
    }


def run_tools(state: HelpdeskState) -> HelpdeskState:
    """Mỗi ID nhận một phản hồi. Chỉ nối các message và sự kiện mới vào reducer."""
    history = state.get("messages", [])
    if not history or history[-1].get("role") != "assistant":
        return {}
    calls = history[-1].get("tool_calls") or []
    if not calls or state.get("blocked") or state.get("schema_error"):
        return {}

    ticket_id = state.get("ticket_id")
    seen = set(state.get("tool_signatures", []))
    messages = []
    events = []
    repeated = False
    for call in calls:
        name = call["function"]["name"]
        try:
            arguments = json.loads(call["function"]["arguments"])
        except (ValueError, TypeError, RecursionError):
            arguments = None
        if not isinstance(arguments, dict):
            arguments = None

        signature = _signature(name, arguments)
        if repeated or signature in seen:
            # Sau khi dừng vẫn phải trả đủ ID cho cả nhóm, kể cả các lệnh chưa chạy.
            repeated = True
            result = fail("invalid_input", LOOP_DETECTED)
        else:
            seen.add(signature)
            start = perf_counter_ns()
            result = _dispatch(state, name, arguments)
            if name == "create_ticket" and result["ok"]:
                ticket_id = result["data"]["ticket_id"]
            events.append(tool_event(call["id"], name, result, start))
        messages.append({
            "role": "tool",
            "tool_call_id": call["id"],
            "content": json.dumps(result, ensure_ascii=False),
        })

    update: HelpdeskState = {
        "messages": messages,
        "tool_signatures": sorted(seen),
        "ticket_id": ticket_id,
        "audit_events": events,
    }
    if repeated:
        answer = LOOP_DETECTED
        if ticket_id:
            answer = (
                f"{SHOP_NAME} đã ghi nhận phiếu {ticket_id} và dừng thao tác lặp. "
                "Bạn có thể dùng mã này để theo dõi yêu cầu."
            )
        update["answer"] = answer
        update["error_message"] = LOOP_DETECTED
        messages.append({"role": "assistant", "content": answer})
    return update
