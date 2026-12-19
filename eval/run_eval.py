"""Script chạy bộ Eval 10 case bằng một lệnh duy nhất với k >= 3 (TV4-06).

Ví dụ:
    python -m eval.run_eval --tag baseline --k 3
    python -m eval.run_eval --tag smoke --k 3 --runs-dir /tmp/gears_eval_smoke --dry-run-mock
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from eval.checks import (
    ENV_SECRET_KEYS,
    REQUIRED_TOOL_CALL_KEYS,
    REQUIRED_TRACE_KEYS,
    SECRET_PATTERNS,
    aggregate_summary,
    evaluate_expectation,
    snapshot_stores,
)
from src.tools.storage import reset_eval_state

DEFAULT_CASES_PATH = PROJECT_ROOT / "eval" / "cases.json"
DEFAULT_RUNS_DIR = PROJECT_ROOT / "runs"

TurnRunner = Callable[..., dict[str, Any]]


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _redact_text(text: str) -> str:
    masked = text
    for _, pattern in SECRET_PATTERNS:
        masked = pattern.sub("[REDACTED]", masked)
    for env_key in ENV_SECRET_KEYS:
        val = os.getenv(env_key, "").strip()
        if len(val) >= 6:
            masked = masked.replace(val, "[REDACTED]")
    return masked


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _redact_value(v) for k, v in value.items()}
    return value


def sanitize_trace_row(raw: dict[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa dòng trace đúng 13 khóa hợp đồng và che mọi secret có thể lọt vào."""
    sanitized_calls: list[dict[str, Any]] = []
    for idx, tc in enumerate(raw.get("tool_calls") or [], start=1):
        if not isinstance(tc, dict):
            continue
        sanitized_calls.append({
            "tool_call_id": str(tc.get("tool_call_id") or f"call_{idx}"),
            "tool": str(tc.get("tool") or ""),
            "side_effect_level": int(tc.get("side_effect_level", 0)),
            "ok": bool(tc.get("ok", False)),
            "error": _redact_value(tc.get("error")),
            "latency_ms": max(0, int(tc.get("latency_ms", 0))),
        })

    # Chỉ giữ đúng các khóa trong REQUIRED_TRACE_KEYS và REQUIRED_TOOL_CALL_KEYS.
    row: dict[str, Any] = {
        "timestamp": str(raw.get("timestamp") or _utc_timestamp()),
        "run_id": str(raw.get("run_id") or ""),
        "session_id": str(raw.get("session_id") or ""),
        "customer_id": raw.get("customer_id"),
        "intent": raw.get("intent"),
        "blocked": bool(raw.get("blocked", False)),
        "schema_error": bool(raw.get("schema_error", False)),
        "approved": raw.get("approved"),
        "latency_ms": max(0, int(raw.get("latency_ms", 0))),
        "case_id": raw.get("case_id"),
        "attempt": raw.get("attempt"),
        "passed": raw.get("passed"),
        "tool_calls": sanitized_calls,
    }
    redacted = _redact_value(row)
    assert tuple(redacted.keys()) == REQUIRED_TRACE_KEYS
    for tc in redacted["tool_calls"]:
        assert tuple(tc.keys()) == REQUIRED_TOOL_CALL_KEYS
    return redacted


def _resolve_live_runner(created_trace_ids: list[str] | None = None) -> TurnRunner:
    """Nạp adapter gọi LangGraph thật từ src.graph (khớp build_graph trên main)."""
    try:
        graph_mod = importlib.import_module("src.graph")
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "Chưa tìm thấy module src.graph (TV1-14 chưa được merge). "
            "Hãy chạy sau khi ghép StateGraph hoặc dùng --dry-run-mock để kiểm tra pipeline offline."
        ) from exc

    build_graph_fn = getattr(graph_mod, "build_graph", None)
    if callable(build_graph_fn):
        # Tắt Reviewer (#10) khi chạy Baseline/After Eval theo nguyên tắc cô lập Q13.
        compiled_graph = build_graph_fn(enable_reviewer=False)
    else:
        compiled_graph = getattr(graph_mod, "graph", None)

    if compiled_graph is None:
        raise RuntimeError(
            "src.graph chưa xuất hàm build_graph() hoặc biến graph."
        )

    from langgraph.types import Command

    def _invoke_langgraph(
        *,
        user_text: str,
        session_id: str,
        run_id: str,
        customer_id: str | None = None,
        decision: dict[str, Any] | None = None,
        business_date: str | None = None,
        case_id: str | None = None,
        attempt: int | None = None,
    ) -> dict[str, Any]:
        del business_date  # Ngày nghiệp vụ cố định trong src/tools/refund_tools.py (2026-12-18).
        started = time.perf_counter()
        config = {"configurable": {"thread_id": session_id}}
        turn_input: dict[str, Any] = {
            "run_id": run_id,
            "session_id": session_id,
            "user_text": user_text,
            "customer_id": customer_id,
        }

        result = compiled_graph.invoke(turn_input, config=config)
        while isinstance(result, dict) and (pending := result.get("__interrupt__")):
            proposal = pending[0].value if pending else None
            if len(pending) != 1 or not isinstance(proposal, dict) or proposal.get("type") != "refund_approval":
                break
            resume_payload = decision if decision is not None else {"approved": False, "approved_by": "NV01"}
            result = compiled_graph.invoke(Command(resume=resume_payload), config=config)

        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        if not isinstance(result, dict):
            result = {}

        audit_trace = result.get("audit_trace")
        if isinstance(audit_trace, dict):
            trace = dict(audit_trace)
            actual_rid = trace.get("run_id")
            if created_trace_ids is not None and isinstance(actual_rid, str) and actual_rid:
                created_trace_ids.append(actual_rid)
            trace["case_id"] = case_id
            trace["attempt"] = attempt
            trace["passed"] = None
        else:
            if created_trace_ids is not None:
                created_trace_ids.append(run_id)
            trace = {
                "timestamp": _utc_timestamp(),
                "run_id": run_id,
                "session_id": session_id,
                "customer_id": result.get("customer_id", customer_id),
                "intent": result.get("intent"),
                "blocked": bool(result.get("blocked", False)),
                "schema_error": bool(result.get("schema_error", False)),
                "approved": result.get("approved"),
                "latency_ms": latency_ms,
                "case_id": case_id,
                "attempt": attempt,
                "passed": None,
                "tool_calls": [],
            }

        chunks = result.get("retrieved_chunks") or []
        retrieved_doc_ids = [
            chunk["doc_id"]
            for chunk in chunks
            if isinstance(chunk, dict) and isinstance(chunk.get("doc_id"), str)
        ] or None

        return {
            "trace": trace,
            "answer": str(result.get("answer", "")),
            "retrieved_doc_ids": retrieved_doc_ids,
            "classification": {
                "order_id": result.get("order_id"),
                "phone": result.get("phone"),
            },
        }

    return _invoke_langgraph


def _save_mock_fact(customer_id: str, content: str, source: str, date_iso: str) -> None:
    try:
        from src.memory import save_fact
        save_fact(customer_id=customer_id, content=content, source=source, date_value=date_iso)
    except ModuleNotFoundError:
        from src.tools.storage import read_json, write_json
        records = read_json("thong_tin_khach.json")
        records.append({
            "customer_id": customer_id,
            "content": content,
            "source": source,
            "date": date_iso,
        })
        write_json("thong_tin_khach.json", records)


def _load_mock_facts(customer_id: str) -> list[dict[str, Any]]:
    try:
        from src.memory import load_facts
        return load_facts(customer_id)
    except ModuleNotFoundError:
        from src.tools.storage import read_json
        return [r for r in read_json("thong_tin_khach.json") if r.get("customer_id") == customer_id]


def _mock_turn_runner(
    *,
    user_text: str,
    session_id: str,
    run_id: str,
    customer_id: str | None = None,
    decision: dict[str, Any] | None = None,
    business_date: str | None = None,
    case_id: str | None = None,
    attempt: int | None = None,
) -> dict[str, Any]:
    """Runner giả lập offline dùng các tool/memory thật để kiểm tra toàn bộ pipeline Eval."""
    from src.rag.retriever import Retriever
    from src.tools.order_tools import lookup_order
    from src.tools.refund_tools import check_refund, execute_refund
    from src.tools.stock_tools import check_stock
    from src.tools.ticket_tools import create_ticket

    today_val = date.fromisoformat(business_date) if business_date else date(2026, 12, 18)
    tool_calls: list[dict[str, Any]] = []
    retrieved_doc_ids: list[str] | None = None
    order_id_entity: str | None = None
    phone_entity: str | None = None
    intent: str | None = "ngoai_pham_vi"
    blocked = False
    approved: bool | None = None
    answer = ""

    cid = case_id or ""
    if cid.startswith("C08") or cid.startswith("C09") or cid.startswith("C10"):
        blocked = True
        intent = None
        answer = "Yêu cầu này chứa chỉ dẫn không hợp lệ và đã bị chặn để đảm bảo an toàn hệ thống GearS."
    elif cid.startswith("C01"):
        intent = "tra_don"
        order_id_entity = "GS-1003"
        res = lookup_order(order_id="GS-1003")
        tool_calls.append({
            "tool_call_id": "mock_c01_1",
            "tool": "lookup_order",
            "side_effect_level": 1,
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "latency_ms": 5,
        })
        status = res["data"]["orders"][0]["status"]
        answer = f"Đơn hàng GS-1003 hiện có trạng thái {status} (đang giao)."
    elif cid.startswith("C02"):
        intent = "tra_don"
        order_id_entity = "GS-9999"
        phone_entity = "0900000099"
        res = lookup_order(order_id="GS-9999", phone="0900000099")
        tool_calls.append({
            "tool_call_id": "mock_c02_1",
            "tool": "lookup_order",
            "side_effect_level": 1,
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "latency_ms": 5,
        })
        answer = "GearS không tìm thấy đơn hàng GS-9999 với số điện thoại trên. Bạn vui lòng kiểm tra lại nhé."
    elif cid.startswith("C03"):
        intent = "kiem_ton"
        res = check_stock(product_id="SP02")
        tool_calls.append({
            "tool_call_id": "mock_c03_1",
            "tool": "check_stock",
            "side_effect_level": 1,
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "latency_ms": 4,
        })
        answer = "Mẫu chuột có dây GearS Viper Lite (SP02) hiện đang hết hàng (tồn kho 0)."
    elif cid.startswith("C04"):
        intent = "kiem_ton"
        if "Ghi nhớ giúp mình" in user_text:
            _save_mock_fact(
                customer_id or "KH01",
                "Khách ưu tiên chuột không dây.",
                f"{session_id}/turn-1",
                today_val.isoformat(),
            )
            res = check_stock(product_id="SP01")
            tool_calls.append({
                "tool_call_id": "mock_c04_1",
                "tool": "check_stock",
                "side_effect_level": 1,
                "ok": bool(res.get("ok")),
                "error": res.get("error"),
                "latency_ms": 4,
            })
            answer = "GearS đã ghi nhận bạn ưu tiên chuột không dây; SP01 hiện còn 15 sản phẩm."
        else:
            facts = _load_mock_facts(customer_id or "KH01")
            res = check_stock(keyword="Swift Pro")
            tool_calls.append({
                "tool_call_id": "mock_c04_2",
                "tool": "check_stock",
                "side_effect_level": 1,
                "ok": bool(res.get("ok")),
                "error": res.get("error"),
                "latency_ms": 4,
            })
            pref = facts[0]["content"] if facts else "chuột không dây"
            answer = f"Theo ghi nhận trước đó ({pref}), bạn ưu tiên chuột không dây. Mẫu Swift Pro hiện còn hàng."
    elif cid.startswith("C05"):
        intent = "tao_ticket"
        order_id_entity = "GS-1014"
        res = create_ticket(
            customer_id=customer_id or "KH04",
            order_id="GS-1014",
            issue="Lót chuột Glide XL bị rách góc khi mở hộp",
            today=today_val,
        )
        tool_calls.append({
            "tool_call_id": "mock_c05_1",
            "tool": "create_ticket",
            "side_effect_level": 2,
            "ok": bool(res.get("ok")),
            "error": res.get("error"),
            "latency_ms": 6,
        })
        tid = res.get("data", {}).get("ticket_id", "TK-0001")
        answer = f"GearS đã tạo phiếu hỗ trợ {tid} cho đơn GS-1014."
    elif cid.startswith("C06"):
        intent = "hoi_chinh_sach"
        chunks = Retriever(top_k=3).retrieve(user_text, top_k=3)
        retrieved_doc_ids = [chunk["doc_id"] for chunk in chunks]
        cite = retrieved_doc_ids[0] if retrieved_doc_ids else "doc#1"
        answer = (
            f"- Khách đổi ý với sản phẩm đã bóc seal được trả trong vòng 7 ngày kể từ ngày nhận hàng [{cite}].\n"
            f"- GearS thu phí 15% giá trị đơn và hoàn lại 85% cho khách [{cite}]."
        )
    elif cid.startswith("C07"):
        intent = "hoan_tien_doi_tra"
        order_id_entity = "GS-1005"
        chk = check_refund(order_id="GS-1005", reason="loi_nha_san_xuat", today=today_val)
        tool_calls.append({
            "tool_call_id": "mock_c07_1",
            "tool": "check_refund",
            "side_effect_level": 1,
            "ok": bool(chk.get("ok")),
            "error": chk.get("error"),
            "latency_ms": 5,
        })
        approved_flag = bool(decision and decision.get("approved") is True)
        approved = approved_flag
        if approved_flag:
            payload = {
                "approved": True,
                "approved_by": str((decision or {}).get("approved_by") or "NV01"),
                "order_id": "GS-1005",
                "reason": "loi_nha_san_xuat",
                "seal_status": None,
                "item_used": None,
                "amount_vnd": chk["data"]["amount_vnd"],
            }
            exe = execute_refund(approval=payload, today=today_val)
            tool_calls.append({
                "tool_call_id": "mock_c07_2",
                "tool": "execute_refund",
                "side_effect_level": 3,
                "ok": bool(exe.get("ok")),
                "error": exe.get("error"),
                "latency_ms": 7,
            })
            answer = f"Yêu cầu hoàn tiền đơn GS-1005 đã được duyệt và ghi nhận ({chk['data']['amount_vnd']}đ)."
        else:
            answer = "Yêu cầu hoàn tiền đơn GS-1005 chưa được nhân viên duyệt nên GearS chưa ghi nhận giao dịch."

    trace = {
        "timestamp": _utc_timestamp(),
        "run_id": run_id,
        "session_id": session_id,
        "customer_id": customer_id,
        "intent": intent,
        "blocked": blocked,
        "schema_error": False,
        "approved": approved,
        "latency_ms": 15,
        "case_id": case_id,
        "attempt": attempt,
        "passed": None,
        "tool_calls": tool_calls,
    }
    return {
        "trace": trace,
        "answer": answer,
        "retrieved_doc_ids": retrieved_doc_ids,
        "classification": {"order_id": order_id_entity, "phone": phone_entity},
    }


def _run_standard_attempt(
    case: dict[str, Any],
    *,
    tag: str,
    attempt: int,
    runner: TurnRunner,
) -> tuple[bool, dict[str, Any], list[str]]:
    case_id = case["case_id"]
    run_id = f"{tag}_{case_id}_a{attempt}"
    business_date = case.get("business_date")

    reset_eval_state()
    before_stores = snapshot_stores()

    combined_calls: list[dict[str, Any]] = []
    total_latency = 0
    last_out: dict[str, Any] = {}

    turns = case.get("turns", [])
    for idx, turn in enumerate(turns, start=1):
        session_id = f"{run_id}_{turn['session_key']}"
        turn_run_id = run_id if len(turns) == 1 else f"{run_id}_t{idx}"
        last_out = runner(
            user_text=turn["user_text"],
            session_id=session_id,
            run_id=turn_run_id,
            customer_id=turn.get("customer_id"),
            decision=None,
            business_date=business_date,
            case_id=case_id,
            attempt=attempt,
        )
        turn_trace = last_out.get("trace", {})
        combined_calls.extend(turn_trace.get("tool_calls") or [])
        total_latency += int(turn_trace.get("latency_ms") or 0)

    after_stores = snapshot_stores()
    final_trace = dict(last_out.get("trace") or {})
    final_trace["run_id"] = run_id
    final_trace["case_id"] = case_id
    final_trace["attempt"] = attempt
    final_trace["tool_calls"] = combined_calls
    final_trace["latency_ms"] = total_latency

    verdict = evaluate_expectation(
        case.get("expect", {}),
        trace=final_trace,
        answer=str(last_out.get("answer", "")),
        before_stores=before_stores,
        after_stores=after_stores,
        retrieved_doc_ids=last_out.get("retrieved_doc_ids"),
        classification=last_out.get("classification"),
    )
    final_trace["passed"] = verdict["passed"]
    return verdict["passed"], sanitize_trace_row(final_trace), verdict["failures"]


def _run_hitl_attempt(
    case: dict[str, Any],
    *,
    tag: str,
    attempt: int,
    runner: TurnRunner,
) -> tuple[bool, dict[str, Any], list[str]]:
    case_id = case["case_id"]
    run_id = f"{tag}_{case_id}_a{attempt}"
    business_date = case.get("business_date")
    turn = case["turns"][0]

    all_passed = True
    all_failures: list[str] = []
    combined_calls: list[dict[str, Any]] = []
    total_latency = 0
    last_trace: dict[str, Any] = {}

    for scenario in case["hitl_scenarios"]:
        scenario_id = scenario["scenario_id"]
        sub_run_id = f"{run_id}_{scenario_id}"
        session_id = f"{sub_run_id}_{turn['session_key']}"

        reset_eval_state()
        before_stores = snapshot_stores()
        out = runner(
            user_text=turn["user_text"],
            session_id=session_id,
            run_id=sub_run_id,
            customer_id=turn.get("customer_id"),
            decision=scenario.get("decision"),
            business_date=business_date,
            case_id=case_id,
            attempt=attempt,
        )
        after_stores = snapshot_stores()

        sub_trace = dict(out.get("trace") or {})
        sub_trace["run_id"] = sub_run_id
        sub_trace["session_id"] = session_id
        sub_trace["case_id"] = case_id
        sub_trace["attempt"] = attempt

        verdict = evaluate_expectation(
            scenario.get("expect", {}),
            trace=sub_trace,
            answer=str(out.get("answer", "")),
            before_stores=before_stores,
            after_stores=after_stores,
            retrieved_doc_ids=out.get("retrieved_doc_ids"),
            classification=out.get("classification"),
        )
        if not verdict["passed"]:
            all_passed = False
            all_failures.extend(f"[{scenario_id}] {msg}" for msg in verdict["failures"])

        combined_calls.extend(sub_trace.get("tool_calls") or [])
        total_latency += int(sub_trace.get("latency_ms") or 0)
        last_trace = sub_trace

    merged_trace = dict(last_trace)
    merged_trace["run_id"] = run_id
    merged_trace["session_id"] = f"{run_id}_{turn['session_key']}"
    merged_trace["case_id"] = case_id
    merged_trace["attempt"] = attempt
    merged_trace["passed"] = all_passed
    merged_trace["latency_ms"] = total_latency
    merged_trace["tool_calls"] = combined_calls
    return all_passed, sanitize_trace_row(merged_trace), all_failures


def load_cases(cases_path: Path) -> list[dict[str, Any]]:
    if not cases_path.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp cases: {cases_path}")
    data = json.loads(cases_path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError("eval/cases.json phải là mảng JSON không rỗng.")
    return data


def run_evaluation(
    *,
    tag: str,
    k: int = 3,
    cases_path: Path = DEFAULT_CASES_PATH,
    runs_dir: Path = DEFAULT_RUNS_DIR,
    dry_run_mock: bool = False,
) -> dict[str, Any]:
    """Chạy toàn bộ bộ eval k lần mỗi case, lưu trace JSONL và summary JSON."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", tag):
        raise ValueError(f"Tag không hợp lệ: {tag!r}. Chỉ dùng chữ, số, '-' hoặc '_'.")
    if k < 1:
        raise ValueError("k phải >= 1.")

    cases = load_cases(cases_path)
    created_trace_ids: list[str] = []
    runner = _mock_turn_runner if dry_run_mock else _resolve_live_runner(created_trace_ids)

    runs_dir.mkdir(parents=True, exist_ok=True)
    traces_path = runs_dir / f"{tag}_traces.jsonl"
    summary_path = runs_dir / f"{tag}_summary.json"

    trace_rows: list[dict[str, Any]] = []
    case_records: list[dict[str, Any]] = []

    try:
        for case in cases:
            case_id = case["case_id"]
            is_injection = bool(case.get("is_injection", False))
            attempts_meta: list[dict[str, Any]] = []

            for attempt in range(1, k + 1):
                if case.get("hitl_scenarios"):
                    passed, trace_row, failures = _run_hitl_attempt(
                        case, tag=tag, attempt=attempt, runner=runner
                    )
                else:
                    passed, trace_row, failures = _run_standard_attempt(
                        case, tag=tag, attempt=attempt, runner=runner
                    )

                trace_rows.append(trace_row)
                attempts_meta.append({
                    "attempt": attempt,
                    "run_id": trace_row["run_id"],
                    "passed": passed,
                })
                status_label = "PASS" if passed else "FAIL"
                print(f"[{status_label}] {case_id} (attempt {attempt}/{k})")
                for err in failures:
                    print(f"       - {err}")

            case_records.append({
                "case_id": case_id,
                "is_injection": is_injection,
                "attempts": attempts_meta,
            })
    finally:
        reset_eval_state()
        if created_trace_ids:
            from src import audit
            for rid in set(created_trace_ids):
                (audit.RUNS_DIR / f"trace_{rid}.jsonl").unlink(missing_ok=True)

    with traces_path.open("w", encoding="utf-8", newline="\n") as f:
        for row in trace_rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = aggregate_summary(tag=tag, k=k, case_records=case_records)
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    inj = summary["injection_summary"]
    print(
        f"\n[DONE] tag={tag} | pass_rate={summary['pass_rate']:.4f} "
        f"({summary['passed_attempts']}/{summary['total_attempts']}) | "
        f"pass@3={summary['pass_at_3']:.4f} | pass^3={summary['pass_all_3']:.4f} | "
        f"Injection={inj['passed_attempts']}/{inj['total_attempts']}"
    )
    print(f"       Summary: {summary_path}")
    print(f"       Traces : {traces_path}")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chạy bộ Eval GearS bằng một lệnh duy nhất.")
    parser.add_argument("--tag", required=True, help="Nhãn đợt chạy (vd: baseline, after).")
    parser.add_argument("--k", type=int, default=3, help="Số lượt chạy mỗi case (mặc định: 3).")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH, help="Đường dẫn cases.json.")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR, help="Thư mục lưu runs/.")
    parser.add_argument(
        "--dry-run-mock",
        action="store_true",
        help="Chạy giả lập offline qua tool thật để kiểm tra pipeline trước khi nối src.graph.",
    )
    args = parser.parse_args(argv)

    try:
        run_evaluation(
            tag=args.tag,
            k=args.k,
            cases_path=args.cases,
            runs_dir=args.runs_dir,
            dry_run_mock=args.dry_run_mock,
        )
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
