"""Evaluate the offline GearS policy retriever against the RAG golden set."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Iterable, Sequence


PROJECT_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_RAG_PATH = PROJECT_ROOT / "eval" / "golden_rag.json"
RAG_REPORT_PATH = PROJECT_ROOT / "runs" / "rag_eval.json"

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.rag.retriever import RetrievedChunk, Retriever


def load_golden_set(path: Path | str = GOLDEN_RAG_PATH) -> list[dict]:
    """Đọc bộ câu hỏi golden từ JSON và kiểm tra cấu trúc tối thiểu."""
    golden_path = Path(path)
    if not golden_path.is_file():
        raise FileNotFoundError(f"Golden RAG file not found: {golden_path}")

    with golden_path.open("r", encoding="utf-8") as golden_file:
        cases = json.load(golden_file)

    if not isinstance(cases, list):
        raise ValueError("Golden RAG JSON must contain a JSON array")
    if len(cases) != 8:
        raise ValueError("Golden RAG JSON must contain exactly 8 cases")

    for index, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            raise ValueError(f"Golden case {index} must be a JSON object")
        if not isinstance(case.get("question"), str) or not case["question"].strip():
            raise ValueError(f"Golden case {index} must have a non-empty question")

        relevant_doc_ids = case.get("relevant_doc_ids")
        if (
            not isinstance(relevant_doc_ids, list)
            or not relevant_doc_ids
            or not all(isinstance(doc_id, str) for doc_id in relevant_doc_ids)
        ):
            raise ValueError(
                f"Golden case {index} must have a non-empty relevant_doc_ids array"
            )

        relevant_sources = case.get("relevant_sources")
        if (
            not isinstance(relevant_sources, list)
            or not relevant_sources
            or not all(isinstance(source, str) for source in relevant_sources)
        ):
            raise ValueError(
                f"Golden case {index} must have a non-empty relevant_sources array"
            )

    return cases


def calculate_recall(
    retrieved_doc_ids: Iterable[str],
    relevant_doc_ids: Iterable[str],
) -> float:
    """Tính Recall@k theo công thức số đoạn liên quan truy hồi / tổng đoạn liên quan."""
    retrieved = set(retrieved_doc_ids)
    relevant = set(relevant_doc_ids)
    if not relevant:
        return 0.0
    return len(retrieved & relevant) / len(relevant)


def evaluate_case(
    retriever: Retriever,
    case: dict,
    k: int = 3,
) -> dict:
    """Chạy truy hồi cho một câu golden và tính kết quả truy hồi chi tiết."""
    if k < 1:
        raise ValueError("k must be at least 1")

    question = case["question"]
    relevant_doc_ids = case["relevant_doc_ids"]
    relevant_sources = case["relevant_sources"]
    retrieved_chunks: Sequence[RetrievedChunk] = retriever.retrieve(
        question,
        top_k=k,
    )
    retrieved_doc_ids = [chunk["doc_id"] for chunk in retrieved_chunks]
    retrieved_sources = [chunk["source"] for chunk in retrieved_chunks]

    recall = calculate_recall(retrieved_doc_ids, relevant_doc_ids)
    relevant_retrieved = [
        doc_id
        for doc_id in relevant_doc_ids
        if doc_id in retrieved_doc_ids
    ]
    missing_doc_ids = [
        doc_id
        for doc_id in relevant_doc_ids
        if doc_id not in retrieved_doc_ids
    ]
    source_hit = bool(set(relevant_sources) & set(retrieved_sources))

    return {
        "question": question,
        "relevant_doc_ids": relevant_doc_ids,
        "relevant_sources": relevant_sources,
        "retrieved_doc_ids": retrieved_doc_ids,
        "retrieved_sources": retrieved_sources,
        "relevant_retrieved": relevant_retrieved,
        "missing_doc_ids": missing_doc_ids,
        "recall": round(recall, 6),
        "source_hit": source_hit,
        "full_hit": recall == 1.0,
    }


def evaluate_rag(
    k: int = 3,
    golden_path: Path | str = GOLDEN_RAG_PATH,
    retriever: Retriever | None = None,
) -> dict:
    """Chấm toàn bộ golden set và trả báo cáo Recall@k trung bình."""
    if k < 1:
        raise ValueError("k must be at least 1")

    cases = load_golden_set(golden_path)
    policy_retriever = retriever if retriever is not None else Retriever(top_k=k)
    case_results = [
        evaluate_case(policy_retriever, case, k=k)
        for case in cases
    ]
    recall_values = [case["recall"] for case in case_results]
    recall_at_k = (
        sum(recall_values) / len(recall_values)
        if recall_values
        else 0.0
    )
    full_hits = sum(1 for case in case_results if case["full_hit"])

    return {
        "k": k,
        "case_count": len(case_results),
        "hit_count": full_hits,
        "full_hit_rate": round(full_hits / len(case_results), 6),
        "recall_at_k": round(recall_at_k, 6),
        "recall_at_3": round(recall_at_k, 6) if k == 3 else None,
        "cases": case_results,
    }


def save_report(report: dict, output_path: Path | str = RAG_REPORT_PATH) -> Path:
    """Ghi báo cáo đánh giá RAG ra JSON UTF-8 và tạo thư mục đích nếu cần."""
    report_path = Path(output_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as report_file:
        json.dump(report, report_file, ensure_ascii=False, indent=2)
    return report_path


def run_eval(
    k: int = 3,
    golden_path: Path | str = GOLDEN_RAG_PATH,
    output_path: Path | str = RAG_REPORT_PATH,
) -> dict:
    """Chạy đánh giá Recall@k, lưu báo cáo và trả report trong bộ nhớ."""
    report = evaluate_rag(k=k, golden_path=golden_path)
    save_report(report, output_path)
    return report


def main() -> None:
    """Điểm chạy mặc định của script: đánh giá top-3 và ghi `runs/rag_eval.json`."""
    report = run_eval(k=3)
    print(
        "RAG Recall@3: "
        f"{report['recall_at_3']:.4f} "
        f"({report['hit_count']}/{report['case_count']} full hits)"
    )


if __name__ == "__main__":
    main()
