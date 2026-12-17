"""Tool kiểm tra tồn kho GearS (TV23-15, tính năng 2)."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from src.tools.contracts import ToolContract, fail, ok
from src.tools.storage import StorageError, read_json

PRODUCT_PATTERN = r"^SP[0-9]+$"

CHECK_STOCK = ToolContract(
    name="check_stock",
    description=(
        "Kiểm tra sản phẩm GearS còn hàng hay hết hàng theo mã sản phẩm hoặc từ khóa. "
        "Dùng khi khách hỏi một mẫu chuột, bàn phím, tai nghe... còn hàng không, giá bao nhiêu. "
        "Không dùng để tra đơn đã đặt (dùng lookup_order). "
        "Từ khóa tìm theo tên hoặc danh mục, không phân biệt hoa thường và dấu tiếng Việt; "
        "nếu có cả mã và từ khóa, sản phẩm phải khớp cả hai. "
        "Trả về {products: [...]} gồm product_id, name, category, price_vnd, stock. stock = 0 nghĩa là hết hàng."
    ),
    parameters={
        "type": "object",
        "properties": {
            "product_id": {
                "type": "string",
                "pattern": PRODUCT_PATTERN,
                "description": "Mã sản phẩm dạng SP và chữ số, ví dụ SP05.",
            },
            "keyword": {
                "type": "string",
                "description": "Từ khóa tên hoặc loại sản phẩm, ví dụ 'tai nghe' hoặc 'ban phim khong day'.",
            },
        },
        "additionalProperties": False,
    },
    examples=(
        'Khách hỏi "tai nghe không dây còn hàng không?" -> check_stock(keyword="tai nghe không dây")',
        'Khách hỏi "SP04 còn không shop?" -> check_stock(product_id="SP04")',
    ),
    side_effect_level=1,
)


def normalize_text(text: str) -> str:
    """Bỏ dấu tiếng Việt, đổi đ thành d, chữ thường, mọi ký tự không phải chữ số thành khoảng trắng."""
    text = text.replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFD", text)
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    text = re.sub(r"[^0-9a-z]+", " ", text.lower())
    return text.strip()


def _clean(value: Any) -> Any:
    """Coi None và chuỗi rỗng là 'không cung cấp'."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


def check_stock(
    *,
    product_id: str | None = None,
    keyword: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Tìm sản phẩm theo mã, từ khóa hoặc cả hai. data_dir chỉ dùng cho test."""
    product_id, keyword = _clean(product_id), _clean(keyword)
    if product_id is None and keyword is None:
        return fail("invalid_input", "Bạn cho GearS biết tên hoặc mã sản phẩm cần kiểm tra nhé.")

    if product_id is not None:
        if not isinstance(product_id, str):
            return fail("invalid_input", "product_id phải là chuỗi dạng SP và chữ số, ví dụ SP05.")
        product_id = product_id.strip().upper()
        if not re.fullmatch(PRODUCT_PATTERN, product_id):
            return fail("invalid_input", "Mã sản phẩm có dạng SP và chữ số, ví dụ SP05. Thử tìm bằng từ khóa tên sản phẩm.")

    tokens: list[str] = []
    if keyword is not None:
        if not isinstance(keyword, str):
            return fail("invalid_input", "keyword phải là chuỗi, ví dụ 'tai nghe'.")
        tokens = normalize_text(keyword).split()
        if not tokens:
            return fail("invalid_input", "Từ khóa không có chữ hoặc số. Hỏi lại khách tên sản phẩm.")

    try:
        products = read_json("san_pham.json", data_dir)
    except StorageError:
        return fail("storage_error", "Hệ thống tồn kho đang lỗi. Báo khách thử lại sau.")

    matches = []
    for product in products:
        if product_id is not None and product["product_id"] != product_id:
            continue
        searchable = normalize_text(f"{product['name']} {product['category']}").split()
        if all(token in searchable for token in tokens):
            matches.append(product)

    if not matches:
        return fail("not_found", "Không có sản phẩm phù hợp. Nhờ khách kiểm tra lại tên hoặc thử từ khóa ngắn hơn, không gọi lại với cùng tham số.")

    matches.sort(key=lambda product: product["product_id"])
    return ok({"products": matches})