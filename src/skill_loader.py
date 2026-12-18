"""Bộ nạp và kiểm tra cấu trúc SKILL.md cho Helpdesk Agent GearS (TV4-02, tính năng #5)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = PROJECT_ROOT / "skills"

SKILL_NAME_PATTERN = re.compile(r"^[a-z0-9_]+$")
HEADING_H2_PATTERN = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
CHECKLIST_ITEM_PATTERN = re.compile(r"^\s*-\s+\[\s\]\s+\S+", re.MULTILINE)
WORKFLOW_STEP_PATTERN = re.compile(r"^(?:###\s+Bước\s+\d+|\s*\d+\.\s+\S+)", re.MULTILINE)

# Các mục bắt buộc phải xuất hiện trong mọi SKILL.md (so khớp không phân biệt hoa thường).
REQUIRED_SECTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "muc_tieu": ("mục tiêu",),
    "dau_vao": ("đầu vào",),
    "workflow": ("workflow", "quy trình"),
    "checklist": ("bước tự kiểm", "checklist", "bước kiểm"),
    "handoff": ("chuyển nhân viên", "handoff", "từ chối"),
}


class SkillLoadError(Exception):
    """Lỗi khi không tìm thấy SKILL.md hoặc tệp thiếu cấu trúc workflow/bước kiểm."""


@dataclass(frozen=True)
class SkillDocument:
    """Biểu diễn đã xác thực của một tệp SKILL.md."""

    name: str
    path: Path
    content: str
    sections: tuple[str, ...]
    checklist_count: int


def _resolve_skill_path(skill_name: str, skills_dir: Path | None = None) -> Path:
    """Trả đường dẫn an toàn tới skills/<skill_name>/SKILL.md, chặn path traversal."""
    if not isinstance(skill_name, str) or not SKILL_NAME_PATTERN.fullmatch(skill_name):
        raise SkillLoadError(
            f"Tên skill không hợp lệ: {skill_name!r}. Chỉ dùng chữ thường, số và dấu gạch dưới."
        )
    base = (skills_dir or SKILLS_DIR).resolve()
    skill_path = (base / skill_name / "SKILL.md").resolve()
    if skill_path.parent.parent != base:
        raise SkillLoadError(f"Đường dẫn skill nằm ngoài thư mục cho phép: {skill_name!r}")
    if not skill_path.is_file():
        raise SkillLoadError(f"Không tìm thấy tệp SKILL.md tại {skill_path}")
    return skill_path


def validate_skill_markdown(content: str, skill_name: str = "") -> tuple[tuple[str, ...], int]:
    """Kiểm tra SKILL.md không rỗng và có đủ mục workflow + bước kiểm (checklist)."""
    text = content.strip()
    label = f"skill '{skill_name}'" if skill_name else "SKILL.md"
    if not text:
        raise SkillLoadError(f"Tệp {label} đang rỗng.")
    if not text.startswith("# "):
        raise SkillLoadError(f"Tệp {label} phải bắt đầu bằng tiêu đề mức 1 ('# ...').")

    headings = tuple(match.group(1).strip() for match in HEADING_H2_PATTERN.finditer(text))
    lowered = [heading.lower() for heading in headings]

    missing: list[str] = []
    for section_key, keywords in REQUIRED_SECTION_KEYWORDS.items():
        if not any(any(keyword in heading for keyword in keywords) for heading in lowered):
            missing.append(section_key)
    if missing:
        raise SkillLoadError(f"Tệp {label} thiếu các mục bắt buộc: {', '.join(missing)}")

    if not WORKFLOW_STEP_PATTERN.search(text):
        raise SkillLoadError(f"Tệp {label} phải có các bước workflow rõ ràng (### Bước N hoặc danh sách 1., 2.).")

    checklist_count = len(CHECKLIST_ITEM_PATTERN.findall(text))
    if checklist_count == 0:
        raise SkillLoadError(f"Tệp {label} phải có ít nhất một bước tự kiểm dạng '- [ ] ...'.")

    return headings, checklist_count


def load_skill(skill_name: str = "doi_tra", skills_dir: Path | None = None) -> SkillDocument:
    """Đọc và xác thực SKILL.md theo tên skill."""
    skill_path = _resolve_skill_path(skill_name, skills_dir)
    try:
        content = skill_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SkillLoadError(f"Không đọc được tệp {skill_path}: {exc}") from exc

    sections, checklist_count = validate_skill_markdown(content, skill_name=skill_name)
    return SkillDocument(
        name=skill_name,
        path=skill_path,
        content=content.strip(),
        sections=sections,
        checklist_count=checklist_count,
    )


def load_skill_text(skill_name: str = "doi_tra", skills_dir: Path | None = None) -> str:
    """Helper gọn cho node LangGraph (VD: refund_prepare) lấy trực tiếp nội dung SKILL.md."""
    return load_skill(skill_name=skill_name, skills_dir=skills_dir).content


if __name__ == "__main__":
    doc = load_skill("doi_tra")
    print(f"[OK] Loaded skill '{doc.name}' from {doc.path}")
    print(f"     Sections ({len(doc.sections)}): {', '.join(doc.sections)}")
    print(f"     Checklist items: {doc.checklist_count}")