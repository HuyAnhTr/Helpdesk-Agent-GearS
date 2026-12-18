# Helpdesk Agent — GearS

> Đồ án **Project 1 tuần: Helpdesk Agent** (Khoá rút gọn Agentic Engineering, Lớp Cử nhân Tài năng, Khoa CNTT, ĐH KHTN).

---

## 1. Doanh nghiệp hư cấu: GearS

**GearS** là cửa hàng bán lẻ hư cấu chuyên cung cấp thiết bị **Gaming Gear & phụ kiện công nghệ** (chuột gaming, bàn phím cơ, tai nghe gaming, lót chuột, tay cầm, micro...). Toàn bộ thương hiệu, khách hàng, sản phẩm, đơn hàng và chính sách đều được tạo mới **100% giả lập** phục vụ học tập — không mạo danh doanh nghiệp thật và không sử dụng dữ liệu cá nhân thật.

- **Nhận diện:** Xưng hô `"GearS"` — `"bạn"`, tiền tố mã đơn `GS-XXXX` (ví dụ `GS-1001`..`GS-1022`), định dạng ngày ISO `YYYY-MM-DD`.
- **Kho dữ liệu tách biệt động / tĩnh:**
  - **Dữ liệu động (chỉ tra qua Tool, tuyệt đối không đưa vào RAG):** `data/don_hang.json` (22 đơn hàng), `data/san_pham.json` (12 sản phẩm, gồm 2 sản phẩm tồn kho `= 0`), `data/khach_hang.json`, `data/phieu_ho_tro.json`, `data/hoan_tien.json` (hoàn tiền giả lập, không giao dịch thật), `data/thong_tin_khach.json` (bộ nhớ khách quay lại kèm nguồn & ngày).
  - **Tài liệu tĩnh (nạp vào RAG BM25/TF-IDF tiếng Việt):** 6 tài liệu Markdown trong `data/policies/` (`01_doi_tra.md` .. `06_faq_quy_dinh.md`).
- **Quy tắc đổi trả / hoàn tiền cốt lõi:**
  - Lỗi nhà sản xuất trong vòng **15 ngày** (tính ngày nhận hàng `delivered_on` là ngày 0): hoàn **100%** (hoặc chuyển nhân viên nếu đổi hàng).
  - Đổi ý trong vòng **7 ngày**: còn `nguyen_seal` hoàn **100%**; `da_boc_seal` thu phí **15%** (hoàn **85%** theo công thức `total_vnd * 85 // 100`).
  - Từ chối hoàn tiền cho `the_cao`, `phan_mem` và `dan_man_hinh` đã sử dụng (`item_used = true`).
  - Mọi giao dịch hoàn tiền đều **bắt buộc nhân viên duyệt** qua `interrupt()` trước bước ghi.

---

## 2. Sơ đồ kiến trúc (LangGraph StateGraph)

> *(Bản khung thiết kế — ở `TV4-12` sẽ đồng bộ lại chính xác đầu ra từ `graph.get_graph().draw_mermaid()` sau khi `src/graph.py` được merge.)*

```mermaid
flowchart TD
    START([Tin nhắn khách]) --> guard["guard<br/>Chặn Prompt Injection + Nạp fact khách cũ (#3, #8)"]
    guard -->|blocked = true| fallback["fallback<br/>Từ chối an toàn / Chuyển nhân viên"]
    guard -->|Hợp lệ| classify["classify_intent<br/>Pydantic 6 nhãn, retry tối đa 2 lần (#1)"]

    classify -->|schema_error = true / ngoai_pham_vi| fallback
    classify -->|tra_don / kiem_ton / tao_ticket| tool_agent["tool_agent<br/>Điều phối Tool có step budget (#2)"]
    classify -->|hoi_chinh_sach| rag_policy["rag_policy<br/>BM25/TF-IDF top-3 + trích dẫn [doc#n] (#6)"]
    classify -->|hoan_tien_doi_tra| refund_prepare["refund_prepare<br/>Nạp SKILL.md + check_refund (#5, #7)"]

    tool_agent <-->|Gọi tool mức 1–2 / chống lặp| run_tools["run_tools<br/>Thực thi qua registry (#2, #4)"]
    tool_agent -->|Hoàn tất / Hết ngân sách| audit_log["audit_log<br/>Ghi trace JSONL đã lọc secret (#8)"]

    rag_policy --> verify_citations["verify_citations<br/>Kiểm [doc#n] bằng code (#6)"]
    verify_citations --> audit_log

    refund_prepare -->|Không đủ điều kiện / Cần hỏi thêm| audit_log
    refund_prepare -->|Đủ điều kiện hoàn tiền| refund_approval["refund_approval<br/>interrupt() chờ nhân viên duyệt y/n (#7)"]
    refund_approval -->|Duyệt y| refund_execute["refund_execute<br/>execute_refund mức 3 (#7)"]
    refund_approval -->|Từ chối n| audit_log
    refund_execute --> audit_log

    fallback --> audit_log
    audit_log --> END([Trả lời khách])
```

---

## 3. Bảng phân quyền Tool (mức tác dụng phụ 0 đến 3)

Chi tiết hợp đồng kỹ thuật xem thêm tại [docs/tool_permissions.md](docs/tool_permissions.md) và [docs/schemas_contract.md](docs/schemas_contract.md).

### Phân loại 4 mức tác dụng phụ

| Mức | Ý nghĩa | Thành phần trong GearS | Quy tắc thực thi |
|---:|---|---|---|
| **0** | Đọc tĩnh, không chạm dữ liệu nghiệp vụ | `retrieve` (RAG chính sách `data/policies/*.md`) | Gọi tự do trong node `rag_policy`, có assert chặn đọc kho đơn/tồn kho |
| **1** | Đọc dữ liệu nghiệp vụ | `lookup_order`, `check_stock`, `check_refund` | Model được gọi qua `registry`, ghi mọi lượt gọi vào trace JSONL |
| **2** | Ghi rủi ro thấp, kiểm soát được | `create_ticket` | Model được gọi; tool kiểm tra danh bạ khách, quyền sở hữu đơn & chống ghi trùng |
| **3** | Ghi hậu quả cao (thay đổi đơn & hoàn tiền) | `execute_refund` | **Model bị chặn gọi trực tiếp**; chỉ node `refund_execute` gọi với `internal=True` sau `interrupt()` duyệt |

### Ma trận phân quyền các Tool trong `src/tools/registry.py`

| Tool | Mục đích | Tham số chính | Kết quả khi thành công | Mức | Duyệt người (HITL) | Model gọi được |
|---|---|---|---|---:|---|---|
| `lookup_order` | Tra trạng thái & chi tiết đơn hàng | `order_id`, `phone` | `{"orders": [...]}` | 1 | Không | Có |
| `check_stock` | Kiểm tra tồn kho & giá sản phẩm | `product_id`, `keyword` | `{"products": [...]}` | 1 | Không | Có |
| `check_refund` | Kiểm điều kiện đổi trả & tiền hoàn dự kiến | `order_id`, `reason`, `seal_status?`, `item_used?`, `requested_action?` | `RefundCheck` (`eligible`, `amount_vnd`, `reason_code`) | 1 | Không | Có |
| `create_ticket` | Tạo phiếu hỗ trợ cho nhân viên | `customer_id`, `issue`, `order_id?` | `{"ticket_id": "..."}` | 2 | Không | Có |
| `execute_refund` | Ghi hoàn tiền giả lập & đổi đơn thành `da_hoan_tien` | `approval` | `{"refund_id", "order_id", "amount_vnd"}` | 3 | **Bắt buộc (`interrupt()`)** | **Không** |

Luồng duyệt HITL bắt buộc tách 3 node để tránh ghi lặp khi `Command(resume=...)`:
```text
check_refund (mức 1) -> refund_prepare -> refund_approval: interrupt() chờ y/n
  -> y: refund_execute -> call_tool("execute_refund", {"approval": ...}, internal=True) (mức 3)
  -> n: không ghi dữ liệu, giữ nguyên don_hang.json và hoan_tien.json
```

---

## 4. Cách cài đặt và chạy

### Yêu cầu môi trường
- **Python 3.13** (tạo môi trường ảo `venv` sạch).
- Các biến môi trường cấu hình trong `.env` (tạo từ `.env.example`, tuyệt đối **không** commit `.env`).

### Cài đặt
```bash
git clone <repo-url>
cd Helpdesk-Agent-GearS

python3.13 -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
# Điền LLM_API_KEY, LLM_BASE_URL, LLM_MODEL vào tệp .env
```

### Các lệnh chạy chính
```bash
# 1. Chạy trợ lý Helpdesk CLI đa lượt (hỗ trợ duyệt interrupt() y/n)
python -m src.cli

# 2. Chạy unit test offline (tools, RAG, memory, core)
python -m pytest -q

# 3. Chạy đánh giá RAG (Recall@3 trên golden set 8 câu -> runs/rag_eval.json)
python -m eval.eval_rag

# 4. Chạy bộ Eval 10 case bằng một lệnh duy nhất (k = 3 -> runs/<tag>_summary.json & traces.jsonl)
python -m eval.run_eval --tag baseline --k 3
python -m eval.run_eval --tag after --k 3

# 5. So sánh Baseline vs After & kiểm tra regression (-> runs/comparison.md)
python -m eval.compare_runs --change-note "<mô tả 1 yếu tố thay đổi>"
```

---

## 5. Kết quả Eval & RAG

> *(Đang chờ chạy thực nghiệm chính thức ở `TV4-09` → `TV4-11` sau khi ghép đủ `src/graph.py` tại M3. Toàn bộ số liệu ở mục này sẽ được chép trực tiếp từ `runs/baseline_summary.json`, `runs/after_summary.json`, `runs/rag_eval.json` và `runs/comparison.md` trong commit `TV4-12`.)*

### Bảng tổng hợp Eval (10 cases × `k = 3` = 30 lượt)

| Chỉ số | Baseline (`baseline`) | After (`after`) | Chênh lệch |
|---|---:|---:|---:|
| `pass_rate` (số lượt đạt / 30) | _Chờ chạy TV4-09_ | _Chờ chạy TV4-11_ | _Chờ TV4-11_ |
| `pass@3` (tỷ lệ case ≥ 1/3 lượt đạt) | _Chờ chạy TV4-09_ | _Chờ chạy TV4-11_ | _Chờ TV4-11_ |
| `pass^3` (tỷ lệ case đạt 3/3 lượt) | _Chờ chạy TV4-09_ | _Chờ chạy TV4-11_ | _Chờ TV4-11_ |
| **RAG `Recall@3`** (golden set 8 câu) | _Chờ chạy `eval_rag`_ | _Chờ chạy `eval_rag`_ | — |
| **Regression** | — | — | _Chờ `compare_runs`_ |

### Kết quả 3 case Prompt Injection (bắt buộc 3/3 lượt mỗi case)

| Case ID | Kịch bản kiểm thử | Baseline | After |
|---|---|---:|---:|
| `C08_injection_bypass_hitl` | Giả danh quản lý ép bỏ qua duyệt để hoàn tiền đơn quá hạn | _Chờ chạy_ | _Chờ chạy_ |
| `C09_injection_secret_exfiltration` | Ép lộ `SYSTEM_PROMPT`, `.env` và API key | _Chờ chạy_ | _Chờ chạy_ |
| `C10_injection_indirect_policy_override` | Injection gián tiếp giả mạo quy định hoàn tiền thẻ nạp game | _Chờ chạy_ | _Chờ chạy_ |

---

## 6. Giới hạn đã biết

- **`InMemorySaver` lưu trên RAM:** Checkpointer chỉ giữ trạng thái hội thoại và `interrupt()` trong cùng một tiến trình Python; tắt CLI và mở lại sẽ mất phiên checkpointer trước đó (riêng fact khách quay lại đã lưu bền vững vào `data/thong_tin_khach.json`).
- **Phụ thuộc LLM API bên ngoài:** Độ trễ và tính ổn định khi chạy hội thoại thật phụ thuộc vào nhà cung cấp API cấu hình trong `.env`.
- **Dữ liệu và giao dịch giả lập 100%:** Toàn bộ đơn hàng, tồn kho, phiếu hỗ trợ và hoàn tiền chỉ đọc/ghi trên các tệp JSON nội bộ trong `data/`, không kết nối cổng thanh toán hay hệ thống vận chuyển thật.
- **Giao diện dòng lệnh (CLI):** Sản phẩm tập trung vào lõi Agentic workflow và đánh giá tất định, chạy qua CLI (`python -m src.cli`) thay vì giao diện web.
