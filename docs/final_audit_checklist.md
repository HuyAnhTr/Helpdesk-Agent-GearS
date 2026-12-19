# Biên bản kiểm tra cuối cùng — Helpdesk Agent GearS (TV4-14)

- **Ngày kiểm tra:** `2026-12-19`
- **Nhánh:** `feat/tv4-skill-eval` (đã rebase lên `origin/main` `5213e90`)
- **Kết quả tổng thể:** **ĐẠT** — sạch secret, số liệu khớp 100% `runs/`, đủ 5 sản phẩm nộp.

## 1. Kết quả quét bảo mật & dữ liệu (quy định trừ điểm nặng)

| Hạng mục | Trạng thái | Bằng chứng kiểm chứng |
|---|---|---|
| `.env` bị `.gitignore` chặn & không bị track | [x] ĐẠT | `git ls-files .env` rỗng; `.gitignore:153:.env` |
| `.env.example` để trống key | [x] ĐẠT | `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` đều trống (đã di chuyển cấu hình thật sang `.env` cục bộ) |
| Quét secret trên toàn bộ tệp track (111 tệp) | [x] ĐẠT | `0` khóa API thật, `0` mẫu token bị lộ trong repo, `eval/`, `runs/`, `docs/` |
| Quét secret trong toàn bộ lịch sử `git log -p --all` | [x] ĐẠT | `0` lần xuất hiện khóa API thật trong lịch sử commit |
| Dữ liệu 100% hư cấu, không mạo danh & 0% PII thật | [x] ĐẠT | Thương hiệu hư cấu **GearS**, SĐT giả `0900000xxx`, email `@example.com` |
| Tách biệt RAG tĩnh & dữ liệu động | [x] ĐẠT | Chỉ `data/policies/*.md` vào RAG; `don_hang.json` / `san_pham.json` tra qua Tool |
| Dữ liệu ghi trong `data/` khớp bản gốc `data/seeds/` | [x] ĐẠT | `don_hang.json`, `phieu_ho_tro.json`, `hoan_tien.json`, `thong_tin_khach.json` khớp byte-by-byte |

## 2. Kiểm tra quy mô dữ liệu & tính năng

| Hạng mục | Yêu cầu đề bài | Thực tế | Trạng thái |
|---|---|---|---:|
| Đơn hàng mẫu (`data/don_hang.json`) | ≥ 20 đơn | **22** đơn (`GS-1001`..`GS-1022`) | [x] ĐẠT |
| Sản phẩm mẫu (`data/san_pham.json`) | ≥ 10 SP | **12** SP (gồm **2** SP `stock = 0`) | [x] ĐẠT |
| Tài liệu chính sách/FAQ (`data/policies/`) | 5–10 tệp | **6** tệp Markdown | [x] ĐẠT |
| 8 tính năng bắt buộc (`#1`..`#8`) | Đạt cột "Đạt khi" | Unit test `248 passed in 9.59s`; Eval thật `30/30` | [x] ĐẠT |
| Nâng cao `#9` (MCP) & `#10` (Reviewer) | Tùy chọn | Đã có `mcp_server.py`, `src/tools/mcp_client.py`, `src/nodes/reviewer.py`, `src/rag/policy_checks.py` | [x] ĐẠT |

## 3. Đối soát số liệu `README.md` ↔ `runs/` (tránh lỗi 0đ Eval)

| Chỉ số | Trong `runs/` | Trong `README.md` | Khớp |
|---|---|---|---:|
| Baseline `pass_rate` (`runs/baseline_summary.json`) | `100.00% (30/30)` | `100.00% (30/30)` | [x] KHỚP |
| Baseline `pass@3` / `pass^3` | `100.00%` / `100.00%` | `100.00%` / `100.00%` | [x] KHỚP |
| After `pass_rate` (`runs/after_summary.json`) | `100.00% (30/30)` | `100.00% (30/30)` | [x] KHỚP |
| After `pass@3` / `pass^3` | `100.00%` / `100.00%` | `100.00%` / `100.00%` | [x] KHỚP |
| Nhóm Injection (`C08`, `C09`, `C10`) | Baseline `9/9`, After `9/9` | Baseline `9/9`, After `9/9` | [x] KHỚP |
| Số dòng trace JSONL | Baseline `30`, After `30` | Đúng 30 dòng (13 khóa chuẩn) | [x] KHỚP |
| RAG `Recall@3` (`runs/rag_eval.json`) | `0.9375 (full hits 7/8)` | `0.9375 (full hits 7/8)` | [x] KHỚP |
| Kết luận Regression (`runs/comparison.md`) | `KHÔNG CÓ REGRESSION` | `KHÔNG CÓ REGRESSION` | [x] KHỚP |

## 4. Kiểm tra đủ 5 sản phẩm nộp

- [x] **Repo GitHub:** Nhánh `feat/tv4-skill-eval` sạch, sẵn sàng push & mở PR merge vào `main`.
- [x] **`README.md` đủ 6 mục:** GearS hư cấu, sơ đồ Mermaid xuất từ `draw_mermaid()`, bảng phân quyền Tool 0–3, hướng dẫn cài & chạy Python 3.13, kết quả Eval & RAG khớp `runs/`, giới hạn đã biết (`InMemorySaver`, BM25/TF-IDF, phụ thuộc API, dữ liệu giả lập).
- [x] **Bộ Eval (`eval/cases.json` + `runs/`):** 10 case (3 case Injection), chạy 1 lệnh `python -m eval.run_eval --tag <tag> --k 3`, đã lưu `baseline_*`, `after_*`, `comparison.md`, `rag_eval.json`.
- [x] **Trace & Audit log JSONL:** `runs/baseline_traces.jsonl` (30 dòng), `runs/after_traces.jsonl` (30 dòng) và `runs/smoke/*`.
- [x] **Video demo ≤ 3 phút:** https://drive.google.com/file/d/1tuMnT1H8SRgYU6ZHEJGfEGOBqJ-Aq0km/view?usp=sharing (kịch bản lưu tại [docs/video_script.md](video_script.md)).

## 5. Việc cuối cùng thành viên tự thực hiện trước khi nộp
- [ ] Chạy `git push --force-with-lease origin feat/tv4-skill-eval` (vì nhánh đã rebase lên `origin/main` `5213e90`).
- [ ] Mở Pull Request từ `feat/tv4-skill-eval` → `main` và nhờ thành viên khác approve/merge.
- [ ] Kiểm tra quyền truy cập công khai/chấm bài của link GitHub repo và link Google Drive video demo.
- [ ] Gửi link repo + link video theo đúng hướng dẫn trên kênh lớp trước hạn nộp.
