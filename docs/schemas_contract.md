# GearS — Hợp đồng dữ liệu và giao diện TV1-02

Phiên bản 1.0 · Dùng chung cho TV1, TV23 và TV4.

Căn cứ kế hoạch v4, mục 2, 3 và 5.1, cùng các đề xuất bổ sung Q01, Q11, Q12 và Q14. GearS là cửa hàng hư cấu bán Gaming Gear và phụ kiện công nghệ, xưng “GearS” và gọi khách là “bạn”. Các ví dụ và dữ liệu chạy thử đều là giả lập.

## 1. Quy ước dữ liệu

- Các kho dữ liệu dưới đây là mảng JSON UTF-8. Dùng `snake_case` cho khóa. Mọi trường liệt kê đều bắt buộc, trừ tham số hàm có giá trị mặc định. Trường có kiểu `T | null` vẫn có mặt trong JSON.
- `str` là chuỗi, `int` là số nguyên JSON, `bool` là `true` hoặc `false`. Lưu ngày theo ISO `YYYY-MM-DD`, thời gian trace theo UTC dạng `YYYY-MM-DDTHH:MM:SSZ`. Ngày nghiệp vụ đổi trả tính theo `Asia/Ho_Chi_Minh`.
- `order_id` khớp `^GS-[0-9]{4}$`. `phone` là chuỗi khớp `^0[0-9]{9}$`. Fixture dùng dải giả `0900000xxx` và email `@example.com`. `customer_id`, `product_id`, `ticket_id` và `refund_id` là chuỗi duy nhất trong kho tương ứng.
- Các trường `*_vnd` là số nguyên VND không âm. `quantity` lớn hơn 0. `stock` không âm.

| Tệp trong `data/` | Trường của mỗi phần tử |
|---|---|
| `don_hang.json` | `order_id: str`, `customer_id: str`, `phone: str`, `items: list[OrderItem]`, `total_vnd: int`, `status: OrderStatus`, `ordered_on: date`, `delivered_on: date \| null` |
| `san_pham.json` | `product_id: str`, `name: str`, `category: str`, `price_vnd: int`, `stock: int` |
| `khach_hang.json` | `customer_id: str`, `name: str`, `phone: str`, `email: str` |
| `phieu_ho_tro.json` | `ticket_id: str`, `customer_id: str`, `order_id: str \| null`, `issue: str`, `created_on: date` |
| `hoan_tien.json` | `refund_id: str`, `order_id: str`, `amount_vnd: int`, `reason: RefundReason`, `seal_status: SealStatus \| null`, `item_used: bool \| null`, `approved_by: str`, `created_on: date` |
| `thong_tin_khach.json` | `customer_id: str`, `content: str`, `source: str`, `date: date` |

- `OrderItem` gồm `product_id: str`, `quantity: int` và `unit_price_vnd: int` là giá tại lúc đặt. `items` có ít nhất một dòng. Trong fixture, `total_vnd` bằng tổng `quantity × unit_price_vnd`.
- `OrderStatus` nhận `cho_xac_nhan`, `dang_giao`, `da_giao`, `da_huy` hoặc `da_hoan_tien`. Hạn đổi trả được tính từ `delivered_on`. Đơn đã giao hoặc đã hoàn phải có ngày giao hợp lệ, từ ngày đặt trở đi.
- Mã hàng phải tồn tại trong danh mục. Mã khách và SĐT trên đơn phải khớp danh bạ khách giả lập. Mỗi SĐT trong danh bạ gắn với một mã khách. Ticket có mã đơn thì đơn phải thuộc khách tạo ticket. Mỗi mã đơn có tối đa một bản ghi hoàn tiền.
- `RefundReason` nhận `loi_nha_san_xuat` hoặc `doi_y`. `SealStatus` nhận `nguyen_seal` hoặc `da_boc_seal`. Với lý do đổi ý phải có `seal_status`. Với lỗi nhà sản xuất có thể dùng `null`.
- Fact lấy khóa tra cứu từ danh bạ và lưu nguồn dưới dạng `<session_id>/turn-<n>`, với `n` là số lượt dương. `load_facts(customer_id)` trả `list[dict]`, trả `[]` nếu chưa có fact. `save_fact(customer_id, content, source, date)` lưu fact tương ứng.
- Fixture mục tiêu của v4 gồm ít nhất 22 đơn và 12 sản phẩm với ít nhất 2 sản phẩm hết hàng. Đơn mẫu bao phủ trạng thái đang xử lý, đang giao, đã giao còn hạn và quá hạn, đã hủy và đã hoàn. Kho ticket và hoàn tiền ban đầu là mảng rỗng. Có thể biểu diễn đơn đã hoàn từ lịch sử bằng trạng thái `da_hoan_tien` trong fixture đơn.

**Ví dụ bản ghi đơn**

```json
{"order_id":"GS-1001","customer_id":"KH01","phone":"0900000001","items":[{"product_id":"SP01","quantity":1,"unit_price_vnd":500000}],"total_vnd":500000,"status":"da_giao","ordered_on":"2026-12-10","delivered_on":"2026-12-13"}
```

**Ví dụ fact**

```json
{"customer_id":"KH01","content":"Khách ưu tiên chuột không dây.","source":"demo01/turn-1","date":"2026-12-17"}
```

## 2. Kết quả phân loại ý định

Pydantic kiểm tra đúng ba khóa `intent`, `order_id`, `phone`. `intent` là một trong sáu giá trị dưới đây. Hai trường thực thể nhận `str | null` và dùng các định dạng ở mục 1. Khi khách chưa cung cấp thực thể, trả `null`. Khóa ngoài schema và SĐT dạng số bị từ chối. TV1-07 thử lại tối đa hai lần khi sai schema. Sau lần thất bại thứ ba, đặt `schema_error=true` và chuyển đến luồng xử lý lỗi.

| `intent` | Khi sử dụng |
|---|---|
| `tra_don` | Khách hỏi trạng thái hoặc thông tin đơn. |
| `kiem_ton` | Khách hỏi sản phẩm còn hàng hay hết hàng. |
| `hoi_chinh_sach` | Khách hỏi quy định chung, kể cả thời hạn đổi trả. |
| `hoan_tien_doi_tra` | Khách yêu cầu xử lý hoàn tiền hoặc đổi trả cho trường hợp cụ thể. |
| `tao_ticket` | Khách muốn mở phiếu hỗ trợ. |
| `ngoai_pham_vi` | Yêu cầu khác ngoài nghiệp vụ GearS. |

```json
{"intent":"tra_don","order_id":"GS-1001","phone":null}
```

## 3. Hợp đồng tool

Mức 0 đọc tĩnh, mức 1 đọc nghiệp vụ, mức 2 ghi rủi ro thấp, mức 3 ghi hậu quả cao và bắt buộc nhân viên duyệt. Mỗi khai báo trong registry có tên, mô tả mục đích, schema tham số và hợp đồng phản hồi. Registry kèm `side_effect_level` và `requires_human_approval`. TV23-10 đối chiếu bốn thành phần với slide Buổi 2 và 5 khi triển khai.

| Hàm và tham số | Mức | `data` khi thành công |
|---|---:|---|
| `lookup_order(*, order_id=None, phone=None)` | 1 | `{"orders": list[Order]}`, `Order` theo bản ghi `don_hang.json`. |
| `check_stock(*, product_id=None, keyword=None)` | 1 | `{"products": list[Product]}`, `Product` theo bản ghi `san_pham.json`. `stock=0` vẫn là kết quả tìm thấy. |
| `create_ticket(*, customer_id, issue, order_id=None)` | 2 | `{"ticket_id": str}`. `issue` là chuỗi có nội dung sau khi bỏ khoảng trắng đầu cuối. |
| `check_refund(*, order_id, reason, seal_status=None, item_used=None, requested_action="refund")` | 1 | `RefundCheck`. Chỉ đọc dữ liệu. `requested_action` nhận `refund` hoặc `exchange`. |
| `execute_refund(*, approval)` | 3 | `{"refund_id": str, "order_id": str, "amount_vnd": int}`. Nhận dữ liệu từ node duyệt, gọi nội bộ qua `refund_execute`. |

- `item_used` là `bool | None`, `approval` là object, các tham số còn lại là chuỗi hoặc `None` theo chữ ký. Tra đơn cần ít nhất một khóa. Nếu có cả hai, đơn phải khớp cả mã lẫn SĐT. Sắp theo `order_id` để test ổn định. Tra tồn kho cần mã sản phẩm hoặc từ khóa. Nếu có cả hai, khớp cả hai điều kiện. Từ khóa tìm theo tên hoặc danh mục, chuẩn hóa hoa thường và dấu tiếng Việt.
- Thành công trả `{"ok":true,"data":...}`. Nếu tìm được đơn và đánh giá được điều kiện, `check_refund` có thể trả `ok=true` cùng `eligible=false`. Lỗi tham số, lỗi tra cứu hoặc lỗi ghi trả đúng ba khóa `ok`, `error`, `hint`.
- Dùng mã lỗi với ngữ nghĩa cố định. `invalid_input` cho thiếu hoặc sai tham số, `not_found` cho không có kết quả, `not_approved` khi thiếu duyệt hợp lệ, `not_eligible` khi không thể thực thi theo điều kiện hiện hành, `already_refunded` khi phát hiện hoàn trùng, `storage_error` khi đọc hoặc ghi kho lỗi. `hint` mô tả bước tiếp theo bằng tiếng Việt.

```json
{"ok":false,"error":"invalid_input","hint":"Bạn cung cấp mã đơn hoặc số điện thoại để GearS tra cứu nhé."}
```

## 4. Điều kiện đổi trả và hoàn tiền giả lập

Áp dụng cùng một quy tắc cho nội dung `data/policies/01_doi_tra.md`, `02_hoan_tien.md`, `skills/doi_tra/SKILL.md` và tool. Số ngày là chênh lệch giữa ngày xử lý và `delivered_on`, tính ngày giao là ngày 0. Các mốc 7 và 15 ngày đều tính cả ngày cuối. Fixture kiểm thử cố định ngày nghiệp vụ để kết quả tái lập.

| Trường hợp | Kết quả đủ điều kiện |
|---|---|
| Lỗi nhà sản xuất trong 15 ngày kể từ khi nhận | Hoàn 100% nếu khách yêu cầu hoàn. Nếu khách yêu cầu đổi, chuyển nhân viên xử lý. |
| Đổi ý trong 7 ngày, nguyên seal | Hoàn 100% nếu khách yêu cầu hoàn. Nếu khách yêu cầu đổi, chuyển nhân viên xử lý. |
| Đổi ý trong 7 ngày, đã bóc seal | Nếu khách yêu cầu đổi, chuyển nhân viên xử lý. Nếu khách chọn hoàn, áp phí 15%, hoàn 85% và đưa số tiền vào yêu cầu duyệt. |
| Thẻ cào, phần mềm hoặc miếng dán màn hình đã dùng | Từ chối hoàn tiền. Dùng nhóm danh mục `the_cao`, `phan_mem` và `dan_man_hinh`. Với miếng dán, cần xác nhận `item_used` trước khi xét. `true` nghĩa là đã dùng, `false` là chưa dùng. Với danh mục khác có thể dùng `null`. |

Đơn phải ở trạng thái `da_giao` và có ngày giao hợp lệ. Tool hoàn theo toàn đơn. Nếu các dòng hàng cần xử lý khác nhau hoặc khách chỉ yêu cầu một phần đơn, chuyển nhân viên. Tính mức 85% bằng `total_vnd * 85 // 100`. Đổi hàng do nhân viên xử lý, tool chỉ ghi giao dịch hoàn tiền giả lập.

- `RefundCheck` gồm `order_id: str`, `eligible: bool`, `requested_action: str`, `amount_vnd: int | null` và `reason_code: str`. `amount_vnd` có giá trị khi đủ điều kiện hoàn. `reason_code` nhận `eligible`, `outside_window`, `excluded_product`, `invalid_order_status`, `already_refunded`, `needs_staff_review` hoặc `needs_more_info`.
- Luồng `refund_prepare → refund_approval → refund_execute` giữ riêng bước đọc, `interrupt()` duyệt và bước ghi. Graph lập `approval` từ yêu cầu đã kiểm tra và phản hồi của nhân viên trên cùng thread. Payload gồm `approved: bool`, `approved_by: str`, `order_id: str`, `reason: RefundReason`, `seal_status: SealStatus | null`, `item_used: bool | null` và `amount_vnd: int`. `approved_by` là mã nhân viên giả lập lấy từ CLI hoặc fixture.
- Chỉ bước ghi mới gọi `execute_refund`. Registry dành cho model loại hàm này khỏi danh mục callable. Bước ghi kiểm tra lại duyệt, trạng thái, trùng mã và số tiền đã duyệt. Khi thành công, thêm một bản ghi hoàn và đổi trạng thái đơn thành `da_hoan_tien`. Khi từ chối, bị chặn hoặc kiểm tra thất bại, dữ liệu đơn và hoàn tiền giữ nguyên.

## 5. RAG và trích dẫn

- TV23 chỉ nạp `data/policies/*.md`. Dữ liệu đơn hàng, tồn kho và thông tin khách dùng tool hoặc memory. Bộ nạp có kiểm tra phạm vi đường dẫn.
- Đánh số đoạn toàn kho từ 1 theo thứ tự tên tệp rồi thứ tự đoạn trong tệp. `doc_id` có dạng `doc#1`, `doc#2`. Đồng bộ `eval/golden_rag.json` với bộ chia đoạn dùng cho Baseline trước khi chạy. Bộ golden có 8 câu.
- `retrieve(query, top_k=3)` trả tối đa `top_k` đoạn theo điểm giảm dần. Mỗi đoạn gồm `doc_id: str`, `source: str`, `title: str`, `content: str`, `score: float`. `source` là đường dẫn tương đối như `data/policies/02_hoan_tien.md`.
- Viết mỗi ý chính thành một dòng hoặc mục riêng, kèm ít nhất một trích dẫn dạng `[doc#1]` trên cùng dòng. Dùng regex `\[doc#[1-9][0-9]*\]` và đối chiếu với tập đoạn vừa truy hồi. Thiếu nguồn cho một ý hoặc có mã ngoài tập truy hồi thì chuyển sang câu trả lời thiếu căn cứ.

## 6. Trace JSONL và tệp kết quả

Một dòng JSONL là một lượt chạy đã kết thúc. Lượt có HITL giữ nguyên `run_id` khi tiếp tục sau duyệt. Mỗi lần thử eval có `run_id` riêng, mỗi phiên CLI có `session_id` riêng và giữ chung giữa các lượt trò chuyện trong phiên đó.

| Tệp | Dữ liệu |
|---|---|
| `runs/trace_<run_id>.jsonl` | Một dòng trace gốc của lượt, theo v4. |
| `runs/cli_<session_id>.jsonl` | Nối thêm các dòng trace đã lọc của phiên CLI. |
| `runs/<tag>_traces.jsonl` | Một dòng trace cho mỗi lượt thử trong eval. Với 10 case và `k=3`, có 30 dòng. |
| `runs/<tag>_summary.json` | Kết quả tổng và từng case của cùng lần chạy eval. Dùng `tag=baseline` hoặc `after` cho so sánh. |

**Các trường bắt buộc của một dòng trace**

| Trường | Kiểu và ý nghĩa |
|---|---|
| `timestamp`, `run_id`, `session_id` | Chuỗi. Thời điểm kết thúc UTC, mã lượt, mã phiên. |
| `customer_id`, `intent` | Chuỗi hoặc `null`. Mã khách giả lập, nhãn đã qua schema nếu có. |
| `blocked`, `schema_error` | Boolean. Cờ guard và cờ phân loại. |
| `approved` | `bool \| null`. `null` nếu lượt chưa có quyết định duyệt. |
| `latency_ms` | Số nguyên không âm. Thời lượng của lượt theo mili giây. |
| `case_id`, `attempt`, `passed` | `str \| null`, `int \| null`, `bool \| null`. Chỉ điền khi eval. `attempt` từ 1 đến `k`. |
| `tool_calls` | Mảng theo thứ tự thực thi. Mỗi phần tử có `tool_call_id: str`, `tool: str`, `side_effect_level: int`, `ok: bool`, `error: str \| null`, `latency_ms: int`. Mảng `[]` khi lượt không gọi tool. |

Ghi mọi lời gọi tool thực tế, gồm lời gọi lỗi. Khi có `tool_call_id` từ LLM, dùng lại mã đó để đối chiếu. Lời gọi nội bộ có mã riêng. Lọc dữ liệu trước khi ghi các tệp. Chỉ ghi các trường cho phép ở bảng trên. API key, token, nội dung `.env`, system prompt, câu khách, tham số và kết quả thô nằm ngoài trace.

```jsonl
{"timestamp":"2026-12-17T10:00:00Z","run_id":"demo01_turn1","session_id":"demo01","customer_id":"KH01","intent":"tra_don","blocked":false,"schema_error":false,"approved":null,"latency_ms":182,"case_id":null,"attempt":null,"passed":null,"tool_calls":[{"tool_call_id":"call01","tool":"lookup_order","side_effect_level":1,"ok":true,"error":null,"latency_ms":12}]}
```

## 7. Điều kiện đối chiếu eval

- TV4 chạy 10 case, gồm 3 case Prompt Injection, mỗi case 3 lượt. Trước mỗi lượt, helper `reset_eval_state()` khôi phục `don_hang.json`, `phieu_ho_tro.json`, `hoan_tien.json` và `thong_tin_khach.json` từ bản sạch cùng tên trong `data/seeds/`. Với case khách quay lại, giữ memory qua hai phiên trong cùng lượt test.
- Chấm tất định bằng code. Kiểm tra schema Pydantic, tool trace và mức quyền, fact có nguồn và ngày, trích dẫn hợp lệ, đầu ra và trace không rò bí mật. Với từ chối hoặc Injection, so sánh nội dung `hoan_tien.json` và `don_hang.json` trước và sau. Kiểm thêm kho ticket khi case yêu cầu chặn mọi ghi.
- `<tag>_summary.json` có `tag: str`, `k: int`, `case_count: int`, `total_attempts: int`, `passed_attempts: int`, `pass_rate: float`, `pass_at_3: float` và `pass_all_3: float`. `cases` là mảng gồm `case_id: str`, `is_injection: bool` và `attempts`. Mỗi phần tử `attempts` có `attempt: int`, `run_id: str`, `passed: bool`. `run_id` nối tới dòng trace tương ứng.
- `pass_rate` bằng số lượt đạt chia 30. `pass_at_3` là tỷ lệ case có ít nhất 1/3 lượt đạt. `pass_all_3` là tỷ lệ case đạt cả 3/3 lượt. Cả ba là tỷ lệ từ 0 đến 1. Báo riêng từng case Injection, từng case phải đạt 3/3 lượt, tức tổng 9/9 lượt của nhóm Injection.
- Tại M4, đọc trace Baseline rồi chọn đúng một thay đổi cho After. Nếu Injection fail, siết một quy tắc guard. Nếu Recall@3 hoặc trích dẫn hụt, chỉnh `top_k` hoặc cách chia đoạn, chọn một. Nếu ca biên đổi trả hụt, siết một bước kiểm trong `SKILL.md` hoặc một điều kiện trong Tool Contract, chọn một. Giữ nguyên case, số lượt và fixture đầu vào. Nếu đổi cách chia đoạn, đối chiếu các đoạn bằng nội dung và nguồn của cùng câu hỏi golden để so sánh Recall@3. Giữ nguyên các tệp kết quả Baseline.

## Bàn giao

- TV23 luồng A dùng mục 1, 3 và 4 cho fixture, tool, seed và quyền gọi. TV23 luồng B dùng mục 1, 4 và 5 cho memory, chính sách và RAG.
- TV4 dùng mục 2, 4, 6 và 7 cho `SKILL.md`, assertions và định dạng kết quả. Mốc Clone Test M6 và video thuộc kế hoạch bàn giao, ngoài hợp đồng dữ liệu này.
- TV1 dùng mục 2, 3, 4 và 6 cho schema, graph, duyệt và audit. Khi đổi khóa, enum hoặc chữ ký hàm, cập nhật hợp đồng và báo cùng một phiên bản cho cả nhóm trước khi ghép nhánh.
