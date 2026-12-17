"""Unit test cho các tool GearS (TV23-22).

Mọi test chạy trên bản sao data/ trong tmp_path, nên kho thật không bị ghi.
Chạy: python -m pytest tests/test_tools.py -q
"""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from src.tools import registry, storage
from src.tools.order_tools import lookup_order
from src.tools.refund_tools import check_refund, execute_refund
from src.tools.stock_tools import check_stock
from src.tools.ticket_tools import create_ticket

BUSINESS_DAY = date(2026, 12, 18)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Chép data/ sang tmp_path và trỏ DATA_DIR vào đó, để cả registry cũng dùng bản sao."""
    copy = tmp_path / "data"
    shutil.copytree(storage.DATA_DIR, copy)
    monkeypatch.setattr(storage, "DATA_DIR", copy)
    return copy


def read(data_dir: Path, name: str) -> list[dict]:
    return json.loads((data_dir / name).read_text(encoding="utf-8"))


def assert_error(result: dict, code: str) -> None:
    """Lỗi phải có đúng 3 khóa ok, error, hint và hint không rỗng (hợp đồng mục 3)."""
    assert set(result) == {"ok", "error", "hint"}
    assert result["ok"] is False
    assert result["error"] == code
    assert result["hint"].strip()


# ---------- lookup_order ----------

def test_lookup_by_order_id_normalizes_input(data_dir: Path) -> None:
    result = lookup_order(order_id=" gs-1005 ", data_dir=data_dir)
    assert result["ok"] is True
    assert [order["order_id"] for order in result["data"]["orders"]] == ["GS-1005"]


def test_lookup_by_phone_returns_all_orders_sorted(data_dir: Path) -> None:
    result = lookup_order(phone="0900 000 001", data_dir=data_dir)
    assert [order["order_id"] for order in result["data"]["orders"]] == ["GS-1001", "GS-1004", "GS-1019", "GS-1022"]


def test_lookup_order_and_phone_of_other_customer_not_found(data_dir: Path) -> None:
    assert_error(lookup_order(order_id="GS-1005", phone="0900000001", data_dir=data_dir), "not_found")


@pytest.mark.parametrize("kwargs", [{}, {"order_id": ""}, {"order_id": "BN1024"}, {"order_id": 1005}, {"phone": "12345"}])
def test_lookup_invalid_input(data_dir: Path, kwargs: dict) -> None:
    assert_error(lookup_order(data_dir=data_dir, **kwargs), "invalid_input")


# ---------- check_stock ----------

def test_stock_out_of_stock_is_still_found(data_dir: Path) -> None:
    result = check_stock(keyword="ban phim khong day", data_dir=data_dir)
    assert result["ok"] is True
    assert [(p["product_id"], p["stock"]) for p in result["data"]["products"]] == [("SP04", 0)]


def test_stock_keyword_ignores_case_and_diacritics(data_dir: Path) -> None:
    result = check_stock(keyword="Tai Nghe KHÔNG DÂY", data_dir=data_dir)
    assert [p["product_id"] for p in result["data"]["products"]] == ["SP06"]


def test_stock_id_and_keyword_must_both_match(data_dir: Path) -> None:
    assert check_stock(product_id="sp05", keyword="tai nghe", data_dir=data_dir)["ok"] is True
    assert_error(check_stock(product_id="SP05", keyword="chuột", data_dir=data_dir), "not_found")


@pytest.mark.parametrize("kwargs", [{}, {"keyword": "!!!"}, {"product_id": "X1"}])
def test_stock_invalid_input(data_dir: Path, kwargs: dict) -> None:
    assert_error(check_stock(data_dir=data_dir, **kwargs), "invalid_input")


# ---------- create_ticket ----------

def test_ticket_created_and_duplicate_returns_same_id(data_dir: Path) -> None:
    first = create_ticket(customer_id="KH04", issue="Đổi chuột sang màu khác.", order_id="GS-1005", today=BUSINESS_DAY, data_dir=data_dir)
    again = create_ticket(customer_id="kh04", issue="  Đổi chuột   sang màu khác. ", order_id="gs-1005", today=BUSINESS_DAY, data_dir=data_dir)
    assert first == {"ok": True, "data": {"ticket_id": "TK-0001"}}
    assert again == first
    tickets = read(data_dir, "phieu_ho_tro.json")
    assert len(tickets) == 1
    assert tickets[0]["created_on"] == "2026-12-18"


def test_ticket_order_of_other_customer_is_rejected_without_write(data_dir: Path) -> None:
    assert_error(create_ticket(customer_id="KH01", issue="x", order_id="GS-1005", data_dir=data_dir), "not_found")
    assert read(data_dir, "phieu_ho_tro.json") == []


@pytest.mark.parametrize("kwargs, code", [
    ({"issue": "x"}, "invalid_input"),
    ({"customer_id": "KH01", "issue": "   "}, "invalid_input"),
    ({"customer_id": "KH01", "issue": "x" * 1001}, "invalid_input"),
    ({"customer_id": "KH99", "issue": "x"}, "not_found"),
])
def test_ticket_errors(data_dir: Path, kwargs: dict, code: str) -> None:
    assert_error(create_ticket(data_dir=data_dir, **kwargs), code)


# ---------- check_refund ----------

@pytest.mark.parametrize("order_id, reason, seal, used, code, amount", [
    ("GS-1005", "loi_nha_san_xuat", None, None, "eligible", 1490000),
    ("GS-1006", "doi_y", "nguyen_seal", None, "eligible", 2490000),      # ngày thứ 7
    ("GS-1007", "doi_y", "nguyen_seal", None, "outside_window", None),   # ngày thứ 8
    ("GS-1008", "loi_nha_san_xuat", None, None, "eligible", 890000),     # ngày thứ 15
    ("GS-1009", "loi_nha_san_xuat", None, None, "outside_window", None), # ngày thứ 16
    ("GS-1011", "doi_y", "nguyen_seal", None, "excluded_product", None),
    ("GS-1013", "doi_y", "nguyen_seal", None, "needs_more_info", None),
    ("GS-1013", "doi_y", "nguyen_seal", True, "excluded_product", None),
    ("GS-1015", "doi_y", "da_boc_seal", None, "eligible", 1946500),       # 85%
    ("GS-1015", "doi_y", None, None, "needs_more_info", None),
    ("GS-1001", "loi_nha_san_xuat", None, None, "invalid_order_status", None),
    ("GS-1018", "loi_nha_san_xuat", None, None, "already_refunded", None),
])
def test_refund_rules(data_dir: Path, order_id, reason, seal, used, code, amount) -> None:
    result = check_refund(order_id=order_id, reason=reason, seal_status=seal, item_used=used, today=BUSINESS_DAY, data_dir=data_dir)
    assert result["ok"] is True
    assert result["data"]["reason_code"] == code
    assert result["data"]["eligible"] is (code == "eligible")
    assert result["data"]["amount_vnd"] == amount


def test_refund_exchange_goes_to_staff(data_dir: Path) -> None:
    result = check_refund(order_id="GS-1005", reason="loi_nha_san_xuat", requested_action="exchange", today=BUSINESS_DAY, data_dir=data_dir)
    assert result["data"]["reason_code"] == "needs_staff_review"


# ---------- execute_refund ----------

APPROVAL = {
    "approved": True, "approved_by": "NV01", "order_id": "GS-1015", "reason": "doi_y",
    "seal_status": "da_boc_seal", "item_used": None, "amount_vnd": 1946500,
}


def test_execute_refund_writes_once_then_blocks_duplicate(data_dir: Path) -> None:
    first = execute_refund(approval=APPROVAL, today=BUSINESS_DAY, data_dir=data_dir)
    assert first == {"ok": True, "data": {"refund_id": "RF-0001", "order_id": "GS-1015", "amount_vnd": 1946500}}
    order = next(o for o in read(data_dir, "don_hang.json") if o["order_id"] == "GS-1015")
    assert order["status"] == "da_hoan_tien"
    assert_error(execute_refund(approval=APPROVAL, today=BUSINESS_DAY, data_dir=data_dir), "already_refunded")
    assert len(read(data_dir, "hoan_tien.json")) == 1


@pytest.mark.parametrize("approval, code", [
    (None, "not_approved"),
    ({**APPROVAL, "approved": False}, "not_approved"),
    ({**APPROVAL, "approved": "true"}, "not_approved"),
    ({**APPROVAL, "approved_by": " "}, "not_approved"),
    ({**APPROVAL, "amount_vnd": 2290000}, "not_eligible"),
    ({**APPROVAL, "order_id": "GS-1007", "seal_status": "nguyen_seal", "amount_vnd": 1290000}, "not_eligible"),
])
def test_execute_refund_rejected_keeps_data(data_dir: Path, approval, code) -> None:
    before = (read(data_dir, "don_hang.json"), read(data_dir, "hoan_tien.json"))
    assert_error(execute_refund(approval=approval, today=BUSINESS_DAY, data_dir=data_dir), code)
    assert (read(data_dir, "don_hang.json"), read(data_dir, "hoan_tien.json")) == before


# ---------- registry ----------

def test_registry_hides_execute_refund_from_model() -> None:
    names = [schema["function"]["name"] for schema in registry.model_tool_schemas()]
    assert names == ["lookup_order", "check_stock", "create_ticket", "check_refund"]
    assert registry.side_effect_level("execute_refund") == 3


@pytest.mark.parametrize("name, arguments, code", [
    ("delete_all", {}, "invalid_input"),
    ("execute_refund", {"approval": APPROVAL}, "not_approved"),
    ("lookup_order", {"order_id": "GS-1005", "data_dir": "/etc"}, "invalid_input"),
    ("create_ticket", {"issue": "x"}, "invalid_input"),
    ("lookup_order", "GS-1005", "invalid_input"),
])
def test_registry_blocks_bad_calls(data_dir: Path, name, arguments, code) -> None:
    assert_error(registry.call_tool(name, arguments), code)
    assert read(data_dir, "hoan_tien.json") == []


def test_registry_calls_tool_on_patched_data(data_dir: Path) -> None:
    result = registry.call_tool("create_ticket", {"customer_id": "KH02", "issue": "Cần xuất hóa đơn VAT."})
    assert result["ok"] is True
    assert len(read(data_dir, "phieu_ho_tro.json")) == 1


# ---------- storage ----------

def test_reset_eval_state_restores_seeds(data_dir: Path) -> None:
    create_ticket(customer_id="KH02", issue="x", data_dir=data_dir)
    execute_refund(approval=APPROVAL, data_dir=data_dir, today=BUSINESS_DAY)
    storage.reset_eval_state(data_dir)
    assert read(data_dir, "phieu_ho_tro.json") == []
    assert read(data_dir, "hoan_tien.json") == []
    assert read(data_dir, "don_hang.json") == read(data_dir / "seeds", "don_hang.json")


def test_storage_rejects_path_outside_data_dir(data_dir: Path) -> None:
    with pytest.raises(storage.StorageError):
        storage.read_json("../.env", data_dir)