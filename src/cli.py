"""Chạy phiên trợ lý GearS với python -m src.cli [--customer-id KH04]."""

import argparse
import json
import re
import sys
from uuid import uuid4

from langgraph.types import Command

from src import audit
from src.domain.config import SHOP_NAME
from src.graph import build_graph
from src.tools import storage

EXIT_WORDS = {"/exit", "/quit", "exit", "quit", "thoát"}


def _read(prompt: str) -> str | None:
    try:
        text = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    return None if text.casefold() in EXIT_WORDS else text


def _approve(proposal: dict, staff_id: str) -> bool | None:
    """Chỉ nhận quyết định từ lời nhắc nhân viên, tách khỏi tin nhắn khách."""
    reason = {"doi_y": "đổi ý", "loi_nha_san_xuat": "lỗi nhà sản xuất"}[proposal["reason"]]
    print(f"\n[Nhân viên giả lập {staff_id}] Đơn {proposal['order_id']} · {reason}")
    print(f"Số tiền đề nghị hoàn: {proposal['amount_vnd']:,} VND")
    while True:
        decision = _read("Duyệt hoàn tiền? (y/n) ")
        if decision is None:
            return None
        if decision.lower() in {"y", "n"}:
            return decision.lower() == "y"
        print("Nhập y để duyệt hoặc n để từ chối.")


def _append_trace(session_id: str, trace: dict | None) -> None:
    """Chỉ nối bản đã lọc từ audit_log, mỗi lượt hoàn tất đúng một dòng."""
    if trace is None:
        print("Không có nhật ký cho lượt này.", file=sys.stderr)
        return
    path = audit.RUNS_DIR / f"cli_{session_id}.jsonl"
    try:
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(trace, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        print("Không ghi được nhật ký phiên. Nhật ký riêng của lượt vẫn được giữ.", file=sys.stderr)


def run_session(customer_id: str | None, staff_id: str, *, enable_reviewer: bool = False) -> int:
    graph = build_graph(enable_reviewer=enable_reviewer)
    session_id = uuid4().hex
    config = {"configurable": {"thread_id": session_id}}
    print(f"{SHOP_NAME} · Phiên {session_id} · {customer_id or 'Khách ẩn danh'}")
    print("Nhập câu hỏi hoặc /exit để thoát. Phiên chỉ tồn tại trong lần chạy này.")

    while (text := _read("\nKhách> ")) is not None:
        if not text:
            continue
        result = graph.invoke({"user_text": text, "customer_id": customer_id}, config)
        while pending := result.get("__interrupt__"):
            proposal = pending[0].value
            if len(pending) != 1 or not isinstance(proposal, dict) or proposal.get("type") != "refund_approval":
                print("Yêu cầu duyệt không được hỗ trợ. Dừng phiên.", file=sys.stderr)
                return 1
            approved = _approve(proposal, staff_id)
            if approved is None:
                print("Đã thoát khi đang chờ duyệt. Khoản hoàn tiền chưa được thực hiện.")
                return 0
            decision = {"approved": approved, "approved_by": staff_id}
            result = graph.invoke(Command(resume=decision), config)

        print(f"{SHOP_NAME}> {result['answer']}")
        _append_trace(session_id, result.get("audit_trace"))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m src.cli",
        description=f"Trò chuyện nhiều lượt với trợ lý {SHOP_NAME}. Dùng /exit để thoát.",
        epilog="Duyệt hoàn tiền bằng y hoặc n ở lời nhắc nhân viên. Nhật ký phiên lưu trong runs/cli_<session_id>.jsonl.",
    )
    parser.add_argument("--customer-id", type=str.upper, help="Mã khách giả lập, ví dụ KH04. Mặc định ẩn danh.")
    parser.add_argument("--staff-id", type=str.upper, default="NV01", help="Mã nhân viên giả lập, mặc định NV01.")
    parser.add_argument("--reviewer", action="store_true", help="Kiểm nội dung câu trả lời chính sách trước khi gửi.")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"NV[0-9]{1,62}", args.staff_id):
        parser.error("Mã nhân viên giả lập cần có dạng NV01.")
    if args.customer_id is not None:
        try:
            customers = storage.read_json("khach_hang.json")
        except (storage.StorageError, OSError):
            parser.error("Không đọc được danh bạ khách hàng giả lập.")
        if not any(row["customer_id"] == args.customer_id for row in customers):
            parser.error("Không tìm thấy mã khách trong danh bạ giả lập.")
    return run_session(args.customer_id, args.staff_id, enable_reviewer=args.reviewer)


if __name__ == "__main__":
    raise SystemExit(main())
