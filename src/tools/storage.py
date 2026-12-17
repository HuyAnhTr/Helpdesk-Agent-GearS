"""Đọc và ghi kho JSON của GearS an toàn (TV23-12).

Mọi tool đọc ghi data/*.json qua module này, không tự mở file.
Ghi qua tệp tạm rồi thay thế, nên kho không bị hỏng nửa chừng.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"

# Các kho bị ghi khi agent chạy. Eval khôi phục chúng từ data/seeds/ trước mỗi lượt.
RESET_STORES = ("don_hang.json", "phieu_ho_tro.json", "hoan_tien.json", "thong_tin_khach.json")


class StorageError(Exception):
    """Lỗi đọc hoặc ghi kho. Tool bắt lỗi này và trả fail("storage_error", ...)."""


def data_path(name: str, data_dir: Path | None = None) -> Path:
    """Trả đường dẫn tuyệt đối của một kho, chỉ cho phép tệp .json nằm ngay trong data_dir."""
    base = (data_dir or DATA_DIR).resolve()
    path = (base / name).resolve()
    if path.parent != base or path.suffix != ".json":
        raise StorageError(f"Tên kho không hợp lệ: {name!r}")
    return path


def read_json(name: str, data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Đọc một kho dạng mảng JSON UTF-8."""
    path = data_path(name, data_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise StorageError(f"Không tìm thấy kho {name}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StorageError(f"Kho {name} không phải JSON UTF-8 hợp lệ") from exc
    if not isinstance(data, list):
        raise StorageError(f"Kho {name} phải là một mảng JSON")
    return data


def _dumps(records: list[dict[str, Any]]) -> str:
    """Mỗi bản ghi một dòng, giống định dạng fixture, để git diff chỉ báo dòng thật sự đổi."""
    if not records:
        return "[]\n"
    lines = [f"  {json.dumps(record, ensure_ascii=False)}" for record in records]
    return "[\n" + ",\n".join(lines) + "\n]\n"


def write_json(name: str, records: list[dict[str, Any]], data_dir: Path | None = None) -> None:
    """Ghi đè một kho: ghi ra tệp tạm cùng thư mục, rồi os.replace sang tên thật."""
    path = data_path(name, data_dir)
    text = _dumps(records)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as tmp_file:
            tmp_file.write(text)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        Path(tmp_name).unlink(missing_ok=True)
        raise StorageError(f"Không ghi được kho {name}") from exc


def reset_eval_state(data_dir: Path | None = None) -> list[str]:
    """Chép các kho trong RESET_STORES từ data/seeds/ về data/. Trả danh sách kho đã khôi phục."""
    base = (data_dir or DATA_DIR).resolve()
    seeds = base / "seeds"
    for name in RESET_STORES:
        seed = seeds / name
        if not seed.is_file():
            raise StorageError(f"Thiếu bản seed {name} trong {seeds}")
        shutil.copyfile(seed, data_path(name, base))
    return list(RESET_STORES)