"""Offline Vietnamese policy retriever using BM25 and TF-IDF scoring."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Iterable, Sequence, TypedDict

from .loader_chunker import PolicyChunk, load_policy_chunks


class RetrievedChunk(TypedDict):
    """Cấu trúc một policy chunk kèm điểm truy hồi."""

    doc_id: str
    source: str
    title: str
    content: str
    score: float


_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")
_VIETNAMESE_STOP_WORDS = frozenset(
    {
        "va",
        "la",
        "cua",
        "cho",
        "voi",
        "duoc",
        "mot",
        "cac",
        "co",
        "khong",
        "thi",
        "ve",
        "tai",
        "tu",
    }
)


def normalize_vietnamese_text(text: str) -> str:
    """Chuẩn hóa tiếng Việt bằng cách bỏ dấu, chuyển chữ thường và giữ ký tự chữ/số."""
    normalized = unicodedata.normalize("NFD", text.casefold())
    normalized = "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    )
    normalized = normalized.replace("đ", "d")
    return " ".join(_TOKEN_PATTERN.findall(normalized))


def tokenize(text: str) -> list[str]:
    """Tách văn bản thành token và bỏ các từ dừng tiếng Việt thông dụng."""
    return [
        token
        for token in normalize_vietnamese_text(text).split()
        if token not in _VIETNAMESE_STOP_WORDS
    ]


class Retriever:
    """Truy hồi chunk chính sách bằng tổ hợp BM25 và TF-IDF offline."""

    def __init__(
        self,
        chunks: Sequence[PolicyChunk] | None = None,
        data_dir: Path | str | None = None,
        top_k: int = 3,
    ) -> None:
        """Khởi tạo corpus, chỉ mục từ khóa và số lượng kết quả mặc định.

        Args:
            chunks: Các chunk đã tải sẵn; nếu bỏ trống sẽ gọi loader chính sách.
            data_dir: Thư mục data tùy chọn cho loader.
            top_k: Số chunk trả về mặc định, tối thiểu là 1.
        """
        if top_k < 1:
            raise ValueError("top_k must be at least 1")

        self.top_k = top_k
        self.chunks: list[PolicyChunk] = list(
            chunks if chunks is not None else load_policy_chunks(
                Path(data_dir) if data_dir is not None else None
            )
        )
        self._document_tokens = [
            tokenize(
                f"{chunk['title']} {chunk['title']} {chunk['content']}"
            )
            for chunk in self.chunks
        ]
        self._document_counts = [
            Counter(tokens) for tokens in self._document_tokens
        ]
        self._document_frequencies = Counter(
            term
            for counts in self._document_counts
            for term in counts
        )
        self._document_count = len(self._document_tokens)
        self._average_document_length = (
            sum(len(tokens) for tokens in self._document_tokens)
            / self._document_count
            if self._document_count
            else 0.0
        )
        self._idf = self._build_idf()
        self._tfidf_vectors = [
            self._build_tfidf_vector(tokens)
            for tokens in self._document_tokens
        ]

    def _build_idf(self) -> dict[str, float]:
        """Tính trọng số IDF cho các thuật ngữ xuất hiện trong corpus."""
        document_count = self._document_count
        return {
            term: math.log(
                1.0 + (document_count - frequency + 0.5) / (frequency + 0.5)
            )
            for term, frequency in self._document_frequencies.items()
        }

    def _build_tfidf_vector(self, tokens: Iterable[str]) -> dict[str, float]:
        """Tạo vector TF-IDF thô cho một tài liệu."""
        counts = Counter(tokens)
        vector = {
            term: (1.0 + math.log(count)) * self._idf.get(term, 0.0)
            for term, count in counts.items()
        }
        norm = math.sqrt(sum(value * value for value in vector.values()))
        if norm == 0.0:
            return {}
        return {term: value / norm for term, value in vector.items()}

    def _bm25_scores(self, query_terms: Sequence[str]) -> list[float]:
        """Tính điểm BM25 cho tất cả chunk trong corpus."""
        if not query_terms or not self._document_count:
            return [0.0] * self._document_count

        k1 = 1.5
        b = 0.75
        scores: list[float] = []
        for index, counts in enumerate(self._document_counts):
            document_length = len(self._document_tokens[index])
            length_normalization = (
                1.0 - b
                + b * document_length / self._average_document_length
                if self._average_document_length
                else 1.0
            )
            score = 0.0
            for term in set(query_terms):
                frequency = counts.get(term, 0)
                if frequency == 0:
                    continue
                score += (
                    self._idf.get(term, 0.0)
                    * frequency
                    * (k1 + 1.0)
                    / (frequency + k1 * length_normalization)
                )
            scores.append(score)
        return scores

    def _tfidf_scores(self, query_terms: Sequence[str]) -> list[float]:
        """Tính độ tương đồng cosine TF-IDF giữa truy vấn và từng chunk."""
        query_counts = Counter(query_terms)
        query_vector = {
            term: (1.0 + math.log(count)) * self._idf.get(term, 0.0)
            for term, count in query_counts.items()
        }
        query_norm = math.sqrt(
            sum(value * value for value in query_vector.values())
        )
        if query_norm == 0.0:
            return [0.0] * self._document_count

        normalized_query = {
            term: value / query_norm
            for term, value in query_vector.items()
        }
        return [
            sum(
                normalized_query.get(term, 0.0) * value
                for term, value in document_vector.items()
            )
            for document_vector in self._tfidf_vectors
        ]

    @staticmethod
    def _normalize_scores(scores: Sequence[float]) -> list[float]:
        """Chuẩn hóa điểm về khoảng [0, 1] để kết hợp hai mô hình."""
        maximum = max(scores, default=0.0)
        if maximum <= 0.0:
            return [0.0] * len(scores)
        return [score / maximum for score in scores]

    def retrieve(
        self,
        query: str,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        """Trả về các chunk liên quan nhất, kèm điểm truy hồi hỗn hợp."""
        limit = self.top_k if top_k is None else top_k
        if limit < 1:
            raise ValueError("top_k must be at least 1")
        if not query.strip() or not self.chunks:
            return []

        query_terms = tokenize(query)
        if not query_terms:
            return []

        bm25_scores = self._normalize_scores(self._bm25_scores(query_terms))
        tfidf_scores = self._normalize_scores(self._tfidf_scores(query_terms))
        combined_scores = [
            0.7 * bm25_score + 0.3 * tfidf_score
            for bm25_score, tfidf_score in zip(
                bm25_scores, tfidf_scores, strict=True
            )
        ]

        ranked = sorted(
            range(self._document_count),
            key=lambda index: (
                combined_scores[index],
                self.chunks[index]["doc_id"],
            ),
            reverse=True,
        )
        results: list[RetrievedChunk] = []
        for index in ranked[:limit]:
            score = combined_scores[index]
            if score <= 0.0:
                continue
            chunk = self.chunks[index]
            results.append(
                {
                    "doc_id": chunk["doc_id"],
                    "source": chunk["source"],
                    "title": chunk["title"],
                    "content": chunk["content"],
                    "score": round(score, 6),
                }
            )
        return results

    def search(
        self,
        query: str,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        """Tên gọi ngắn gọn tương đương với ``retrieve``."""
        return self.retrieve(query, top_k)


VietnameseRetriever = Retriever
BM25Retriever = Retriever
VietnameseBM25Retriever = Retriever


def retrieve(
    query: str,
    top_k: int = 3,
    chunks: Sequence[PolicyChunk] | None = None,
    data_dir: Path | str | None = None,
) -> list[RetrievedChunk]:
    """Hàm truy hồi tiện dụng dùng retriever mặc định top_k = 3."""
    retriever = Retriever(
        chunks=chunks,
        data_dir=data_dir,
        top_k=top_k,
    )
    return retriever.retrieve(query)
