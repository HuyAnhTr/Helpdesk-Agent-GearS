"""Schema đầu ra của node phân loại ý định theo hợp đồng TV1-02."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.domain.config import ORDER_PATTERN

Intent = Literal[
    "tra_don",
    "kiem_ton",
    "hoi_chinh_sach",
    "hoan_tien_doi_tra",
    "tao_ticket",
    "ngoai_pham_vi",
]


class GearRequest(BaseModel):
    """Kết quả phân loại gồm đủ ba khóa. Thực thể khách chưa cung cấp nhận null."""

    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    intent: Intent = Field(description="Ý định chính của khách trong lượt hiện tại.")
    order_id: str | None = Field(
        pattern=ORDER_PATTERN,
        description="Mã đơn khách cung cấp hoặc null nếu chưa có.",
    )
    phone: str | None = Field(
        pattern=r"^0[0-9]{9}$",
        description="Số điện thoại gồm 10 chữ số, bắt đầu bằng 0, hoặc null nếu chưa có.",
    )
