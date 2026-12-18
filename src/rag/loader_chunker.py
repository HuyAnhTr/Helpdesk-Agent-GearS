"""Load GearS policy Markdown and split it into stable, citeable chunks."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TypedDict


class PolicyChunk(TypedDict):
    """Cấu trúc dữ liệu của một đoạn policy sau khi đã được tải và chia nhỏ."""

    doc_id: str
    source: str
    title: str
    content: str


_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_FORBIDDEN_NAMES = frozenset({"don_hang.json", "san_pham.json"})
_H1_PATTERN = re.compile(r"^#(?!#)\s+(.+?)\s*#*\s*$")
_H2_PATTERN = re.compile(r"^##(?!#)\s+(.+?)\s*#*\s*$")


def _assert_policy_path(path: Path, data_dir: Path, policies_dir: Path) -> None:
    """Kiểm tra file ứng viên là Markdown và nằm trực tiếp trong thư mục policy hợp lệ.

    Hàm từ chối các tên file cấm, file không có phần mở rộng ``.md`` và
    mọi đường dẫn không thuộc cấu trúc ``data/policies``.
    """
    resolved_data_dir = data_dir.resolve()
    resolved_policies_dir = policies_dir.resolve()
    resolved_path = path.resolve()
    is_allowed = (
        path.name.casefold() not in _FORBIDDEN_NAMES
        and path.suffix.casefold() == ".md"
        and resolved_policies_dir.parent == resolved_data_dir
        and resolved_path.name.casefold() not in _FORBIDDEN_NAMES
        and resolved_path.suffix.casefold() == ".md"
        and resolved_path.parent == resolved_policies_dir
    )
    if not is_allowed:
        message = f"Policy source is outside the allowed Markdown directory: {path}"
        assert is_allowed, message
        raise ValueError(message)


def _clean_content(lines: list[str]) -> str:
    """Ghép các dòng nội dung thành chuỗi, bỏ khoảng trắng thừa ở hai đầu."""
    return "\n".join(lines).strip()


def _split_sections(markdown: str, filename: str) -> list[tuple[str, str]]:
    """Chia nội dung Markdown thành các đoạn theo tiêu đề cấp 2 (``##``).

    Tiêu đề cấp 1 (``#``) được dùng làm tiêu đề tài liệu. Phần mở đầu trước
    tiêu đề cấp 2 đầu tiên sẽ được ghép vào section đầu tiên để không mất nội dung.
    Mỗi kết quả trả về gồm tiêu đề hiển thị đầy đủ và nội dung của đoạn.
    """
    document_title = filename
    has_document_title = False
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current_title: str | None = None
    current_lines: list[str] = []

    for line in markdown.splitlines():
        h1_match = _H1_PATTERN.match(line)
        if h1_match and not has_document_title:
            document_title = h1_match.group(1).strip()
            has_document_title = True
            continue

        h2_match = _H2_PATTERN.match(line)
        if h2_match:
            if current_title is not None:
                sections.append((current_title, current_lines))
            current_title = h2_match.group(1).strip()
            current_lines = []
            continue

        if current_title is None:
            preamble.append(line)
        else:
            current_lines.append(line)

    if current_title is not None:
        sections.append((current_title, current_lines))

    if sections:
        first_title, first_lines = sections[0]
        sections[0] = (first_title, preamble + first_lines)
    elif preamble:
        sections.append((document_title, preamble))

    chunks: list[tuple[str, str]] = []
    for section_title, lines in sections:
        content = _clean_content(lines)
        if not content:
            continue
        title = (
            document_title
            if section_title == document_title
            else f"{document_title} — {section_title}"
        )
        chunks.append((title, content))
    return chunks


def load_policy_chunks(data_dir: Path | None = None) -> list[PolicyChunk]:
    """Tải và chia nhỏ các file policy Markdown theo thứ tự tên file.

    Khi ``data_dir`` không được truyền, hàm dùng thư mục ``data`` của dự án.
    Mỗi chunk nhận một ``doc_id`` ổn định theo thứ tự kết quả và đường dẫn
    nguồn tương đối để có thể phục vụ truy xuất hoặc trích dẫn.

    Args:
        data_dir: Thư mục dữ liệu chứa thư mục con ``policies``.

    Returns:
        Danh sách các chunk policy ở dạng ``PolicyChunk``.

    Raises:
        FileNotFoundError: Khi thư mục ``policies`` không tồn tại.
        AssertionError: Khi phát hiện file policy nằm ngoài thư mục hợp lệ.
    """
    root = Path(data_dir) if data_dir is not None else _PROJECT_ROOT / "data"
    policies_dir = root / "policies"
    if not policies_dir.is_dir():
        raise FileNotFoundError(f"Policy directory not found: {policies_dir}")

    chunks: list[PolicyChunk] = []
    policy_files = sorted(policies_dir.glob("*.md"), key=lambda path: path.name)
    for path in policy_files:
        _assert_policy_path(path, root, policies_dir)
        markdown = path.read_text(encoding="utf-8-sig")
        for title, content in _split_sections(markdown, path.stem):
            chunks.append(
                {
                    "doc_id": f"doc#{len(chunks) + 1}",
                    "source": f"data/policies/{path.name}",
                    "title": title,
                    "content": content,
                }
            )
    return chunks
