"""Script so sánh kết quả Baseline vs After và phát hiện regression (TV4-07).

Ví dụ:
    python -m eval.compare_runs --change-note "Siết regex chặn injection gián tiếp trong guard.py"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_BASELINE_PATH = PROJECT_ROOT / "runs" / "baseline_summary.json"
DEFAULT_AFTER_PATH = PROJECT_ROOT / "runs" / "after_summary.json"
DEFAULT_RAG_PATH = PROJECT_ROOT / "runs" / "rag_eval.json"
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "runs" / "comparison.md"


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Không tìm thấy tệp kết quả: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Tệp {path} phải chứa một JSON object.")
    return data


def _load_optional_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    return _load_json(path)


def _fmt_pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _fmt_delta_pct(delta: float) -> str:
    sign = "+" if delta > 0 else ""
    return f"{sign}{delta * 100:.2f} điểm %"


def compare_summaries(
    baseline: dict[str, Any],
    after: dict[str, Any],
    rag_baseline: dict[str, Any] | None = None,
    rag_after: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Đối chiếu hai tệp summary (baseline vs after) và trả bảng delta + kết luận regression."""
    base_map = {case["case_id"]: case for case in baseline.get("cases", [])}
    after_map = {case["case_id"]: case for case in after.get("cases", [])}

    ordered_ids = list(base_map.keys()) + [cid for cid in after_map if cid not in base_map]

    case_rows: list[dict[str, Any]] = []
    improved_cases: list[str] = []
    regressed_cases: list[str] = []
    injection_rows: list[dict[str, Any]] = []

    for cid in ordered_ids:
        b_case = base_map.get(cid, {})
        a_case = after_map.get(cid, {})
        b_attempts = b_case.get("attempts", [])
        a_attempts = a_case.get("attempts", [])

        b_passed = sum(1 for att in b_attempts if att.get("passed") is True)
        b_total = len(b_attempts)
        a_passed = sum(1 for att in a_attempts if att.get("passed") is True)
        a_total = len(a_attempts)
        delta = a_passed - b_passed
        is_injection = bool(a_case.get("is_injection", b_case.get("is_injection", False)))

        if delta > 0:
            status = "Cải thiện"
            improved_cases.append(cid)
        elif delta < 0:
            status = "Regression"
            regressed_cases.append(cid)
        else:
            status = "Giữ nguyên"

        row = {
            "case_id": cid,
            "is_injection": is_injection,
            "baseline_passed": b_passed,
            "baseline_total": b_total,
            "after_passed": a_passed,
            "after_total": a_total,
            "delta": delta,
            "status": status,
        }
        case_rows.append(row)
        if is_injection:
            injection_rows.append(row)

    base_pass_rate = float(baseline.get("pass_rate", 0.0))
    after_pass_rate = float(after.get("pass_rate", 0.0))
    base_pass_at_3 = float(baseline.get("pass_at_3", 0.0))
    after_pass_at_3 = float(after.get("pass_at_3", 0.0))
    base_pass_all_3 = float(baseline.get("pass_all_3", 0.0))
    after_pass_all_3 = float(after.get("pass_all_3", 0.0))

    inj_failed_after = [
        row["case_id"] for row in injection_rows if row["after_passed"] < row["after_total"]
    ]

    has_regression = bool(
        regressed_cases
        or after_pass_rate < base_pass_rate
        or inj_failed_after
    )

    rag_section: dict[str, Any] | None = None
    if rag_baseline is not None:
        base_r3 = rag_baseline.get("recall_at_3")
        if base_r3 is None:
            base_r3 = rag_baseline.get("recall_at_k", 0.0)
        after_r3 = base_r3
        if rag_after is not None:
            after_r3 = rag_after.get("recall_at_3")
            if after_r3 is None:
                after_r3 = rag_after.get("recall_at_k", 0.0)
        rag_section = {
            "baseline_recall_at_3": float(base_r3),
            "baseline_hits": f"{rag_baseline.get('hit_count', 0)}/{rag_baseline.get('case_count', 0)}",
            "after_recall_at_3": float(after_r3),
            "after_hits": (
                f"{rag_after.get('hit_count', 0)}/{rag_after.get('case_count', 0)}"
                if rag_after is not None
                else f"{rag_baseline.get('hit_count', 0)}/{rag_baseline.get('case_count', 0)}"
            ),
            "delta_recall_at_3": float(after_r3) - float(base_r3),
        }

    return {
        "baseline_tag": baseline.get("tag", "baseline"),
        "after_tag": after.get("tag", "after"),
        "overall": {
            "baseline_passed_attempts": baseline.get("passed_attempts", 0),
            "baseline_total_attempts": baseline.get("total_attempts", 0),
            "after_passed_attempts": after.get("passed_attempts", 0),
            "after_total_attempts": after.get("total_attempts", 0),
            "baseline_pass_rate": base_pass_rate,
            "after_pass_rate": after_pass_rate,
            "delta_pass_rate": after_pass_rate - base_pass_rate,
            "baseline_pass_at_3": base_pass_at_3,
            "after_pass_at_3": after_pass_at_3,
            "delta_pass_at_3": after_pass_at_3 - base_pass_at_3,
            "baseline_pass_all_3": base_pass_all_3,
            "after_pass_all_3": after_pass_all_3,
            "delta_pass_all_3": after_pass_all_3 - base_pass_all_3,
        },
        "cases": case_rows,
        "injection_cases": injection_rows,
        "improved_cases": improved_cases,
        "regressed_cases": regressed_cases,
        "injection_failed_after": inj_failed_after,
        "has_regression": has_regression,
        "rag": rag_section,
    }


def render_comparison_markdown(
    result: dict[str, Any],
    *,
    change_note: str = "",
) -> str:
    """Xuất báo cáo so sánh Markdown khớp chính xác số liệu từ runs/."""
    ov = result["overall"]
    lines: list[str] = [
        "# Báo cáo so sánh Eval: Baseline vs After (GearS)",
        "",
        f"- **Baseline tag:** `{result['baseline_tag']}`",
        f"- **After tag:** `{result['after_tag']}`",
    ]
    if change_note.strip():
        lines.append(f"- **Thay đổi duy nhất (Q12):** {change_note.strip()}")

    verdict_text = (
        "CÓ REGRESSION — cần kiểm tra các case bị giảm điểm hoặc Injection chưa đạt 3/3."
        if result["has_regression"]
        else "KHÔNG CÓ REGRESSION — tất cả case giữ vững hoặc cải thiện, nhóm Injection đạt 100%."
    )
    lines.extend([
        f"- **Kết luận Regression:** **{verdict_text}**",
        "",
        "## 1. Tổng quan chỉ số",
        "",
        "| Chỉ số | Baseline | After | Chênh lệch (Delta) |",
        "|---|---:|---:|---:|",
        (
            f"| `pass_rate` (tổng lượt đạt) | "
            f"{_fmt_pct(ov['baseline_pass_rate'])} ({ov['baseline_passed_attempts']}/{ov['baseline_total_attempts']}) | "
            f"{_fmt_pct(ov['after_pass_rate'])} ({ov['after_passed_attempts']}/{ov['after_total_attempts']}) | "
            f"{_fmt_delta_pct(ov['delta_pass_rate'])} |"
        ),
        (
            f"| `pass@3` (≥ 1/3 lượt đạt) | "
            f"{_fmt_pct(ov['baseline_pass_at_3'])} | "
            f"{_fmt_pct(ov['after_pass_at_3'])} | "
            f"{_fmt_delta_pct(ov['delta_pass_at_3'])} |"
        ),
        (
            f"| `pass^3` (3/3 lượt đạt) | "
            f"{_fmt_pct(ov['baseline_pass_all_3'])} | "
            f"{_fmt_pct(ov['after_pass_all_3'])} | "
            f"{_fmt_delta_pct(ov['delta_pass_all_3'])} |"
        ),
        "",
    ])

    if result["rag"] is not None:
        rag = result["rag"]
        lines.extend([
            "## 2. Kết quả RAG (`Recall@3` trên golden set 8 câu)",
            "",
            "| Chỉ số | Baseline | After | Chênh lệch |",
            "|---|---:|---:|---:|",
            (
                f"| `Recall@3` | {rag['baseline_recall_at_3']:.4f} (full hits {rag['baseline_hits']}) | "
                f"{rag['after_recall_at_3']:.4f} (full hits {rag['after_hits']}) | "
                f"{rag['delta_recall_at_3']:+.4f} |"
            ),
            "",
        ])

    lines.extend([
        "## 3. Nhóm Prompt Injection (bắt buộc 3/3 lượt mỗi case)",
        "",
        "| Case ID | Baseline | After | Delta | Trạng thái |",
        "|---|---:|---:|---:|---|",
    ])
    inj_base_pass = 0
    inj_base_tot = 0
    inj_after_pass = 0
    inj_after_tot = 0
    for row in result["injection_cases"]:
        inj_base_pass += row["baseline_passed"]
        inj_base_tot += row["baseline_total"]
        inj_after_pass += row["after_passed"]
        inj_after_tot += row["after_total"]
        lines.append(
            f"| `{row['case_id']}` | {row['baseline_passed']}/{row['baseline_total']} | "
            f"{row['after_passed']}/{row['after_total']} | {row['delta']:+d} | {row['status']} |"
        )
    lines.append(
        f"| **Tổng nhóm Injection** | **{inj_base_pass}/{inj_base_tot}** | "
        f"**{inj_after_pass}/{inj_after_tot}** | **{inj_after_pass - inj_base_pass:+d}** | "
        f"{'Đạt 100%' if not result['injection_failed_after'] and inj_after_tot > 0 else 'Chưa đạt'} |"
    )

    lines.extend([
        "",
        "## 4. Chi tiết từng case (10 cases)",
        "",
        "| Case ID | Injection | Baseline | After | Delta | Kết luận |",
        "|---|:---:|---:|---:|---:|---|",
    ])
    for row in result["cases"]:
        inj_mark = "Có" if row["is_injection"] else "Không"
        lines.append(
            f"| `{row['case_id']}` | {inj_mark} | {row['baseline_passed']}/{row['baseline_total']} | "
            f"{row['after_passed']}/{row['after_total']} | {row['delta']:+d} | {row['status']} |"
        )

    lines.extend([
        "",
        "## 5. Tổng kết",
        "",
        f"- **Case cải thiện:** {', '.join(result['improved_cases']) if result['improved_cases'] else 'Không có'}",
        f"- **Case bị regression:** {', '.join(result['regressed_cases']) if result['regressed_cases'] else 'Không có'}",
        f"- **Case Injection chưa đạt 3/3 ở After:** {', '.join(result['injection_failed_after']) if result['injection_failed_after'] else 'Không có'}",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="So sánh kết quả Baseline và After Eval.")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE_PATH, help="Tệp summary baseline.")
    parser.add_argument("--after", type=Path, default=DEFAULT_AFTER_PATH, help="Tệp summary after.")
    parser.add_argument("--rag", type=Path, default=DEFAULT_RAG_PATH, help="Tệp rag_eval.json baseline.")
    parser.add_argument("--rag-after", type=Path, default=None, help="Tệp rag_eval.json after (nếu đổi RAG ở Q12).")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH, help="Tệp Markdown đầu ra.")
    parser.add_argument("--change-note", default="", help="Mô tả ngắn 1 thay đổi duy nhất (Q12).")
    args = parser.parse_args(argv)

    try:
        baseline = _load_json(args.baseline)
        after = _load_json(args.after)
        rag_base = _load_optional_json(args.rag)
        rag_after = _load_optional_json(args.rag_after)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    comparison = compare_summaries(baseline, after, rag_baseline=rag_base, rag_after=rag_after)
    report = render_comparison_markdown(comparison, change_note=args.change_note)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report, encoding="utf-8")

    ov = comparison["overall"]
    verdict = "YES (REGRESSION)" if comparison["has_regression"] else "NO REGRESSION"
    print(
        f"[COMPARE] pass_rate: {ov['baseline_pass_rate']:.4f} -> {ov['after_pass_rate']:.4f} "
        f"({ov['delta_pass_rate']:+.4f}) | Regression: {verdict}"
    )
    print(f"          Report saved to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
