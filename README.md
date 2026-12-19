# AI Together · LibeTech AI OS

**Bản web đã nghiệm thu là 0.9.8 theo [biên bản phát hành](docs/RUNBOOK-098-20261207.md#L3-L5).** AI Together gồm ứng dụng LibeTech AI OS, bot `libetech` và bảng việc của Team Tech. Phát triển trên `libetech-ai-os`. Nhánh `main` giữ ứng dụng lab cũ.

- [Sổ yêu cầu và thiết kế](docs/SO-YEU-CAU-THIET-KE.md) — tìm yêu cầu theo mã, kênh nhận việc, nguồn quyết định, quyền và câu mở.
- [Lộ trình](docs/IMPLEMENTATION-ROADMAP.md) — xem từng giai đoạn, bằng chứng còn thiếu và thứ tự làm tiếp.
- [Kiến trúc ứng dụng](docs/ARCHITECTURE.md) · [Tài khoản và PostgreSQL](docs/SPEC-002-identity-postgres.md) · [Sổ dự án và tài liệu](docs/ADR-002-project-document-ownership.md).

## Đọc đúng trạng thái

| Mốc giờ Việt Nam | Bằng chứng | Giới hạn |
|---|---|---|
| 09/12/2026, 20:30 | [Runbook 0.9.8, dòng 3–5](docs/RUNBOOK-098-20261207.md#L3-L5) ghi gói `0.9.8-20261209b` đạt 5/5 mục §8. | [DELIVERY-028](docs/DELIVERY-028-ops-backup-release-098-20261207.md) mô tả gói trước triển khai. Bản sửa runbook 1.13 có sau nghiệm thu. |
| 09/12 · mốc nghiệm thu | [Kiểm bản đang nạp](docs/RUNBOOK-098-20261207.md#L4394-L4400) của gói này dùng cầu nối 0.3.7. | Khi kiểm bản mới, đối chiếu biên nhận đúng tiến trình của lần triển khai đó. Không suy phiên bản hiện tại từ tệp trong Git. |
| 18/12 | [OQ-72](docs/OPEN-QUESTIONS.md#L1396-L1400) có phương án sao lưu ngoài máy và tiêu chí nghiệm thu. | Mã đã gộp, tính năng mặc định tắt. |

## Làm việc với hệ thống

Đăng ký hoặc nhận lời mời, tự đặt mật khẩu, vào phiên tổ chức, lấy mã ghép có hiệu lực năm phút và gửi qua tin riêng với bot. Quyền tra cứu phụ thuộc đồng thời vào tài khoản đã ghép và phạm vi của kênh. Danh tính do hệ thống xác minh. Đăng ký không tự cấp quyền truy cập dự án. Xem [các điểm cần cập nhật về quyền](docs/SO-YEU-CAU-THIET-KE.md#cau-mo).

Yêu cầu Tech đi qua bot. Biên nhận IN cho biết hệ thống đã ghi nhận. Muốn kiểm việc đã tạo, tra tiếp quyết định, mã việc và người thực hiện. Tiến độ nội bộ cập nhật trên bảng AI Together. Việc do BU giao giữ liên kết tới thẻ gốc để tránh nhập hai lần.

## Chạy thử cục bộ

Dùng dữ liệu mẫu PGlite và cấu hình demo tách biệt. Không kết nối demo với cơ sở dữ liệu thật.

```sh
npm ci --ignore-scripts
npm run build
npm run start:demo
```

Kiểm mã bằng `npm run typecheck`, `npm test -- --coverage` và `python3 -m unittest discover -s tests -p 'test_bot_bridge.py'`. Kiểm điều kiện của từng bộ thử trước khi dùng PostgreSQL. [Kịch bản npm](package.json) tách chế độ demo và chế độ máy chủ.

Cấu hình máy chủ do vận hành quản lý riêng. Xem [kết nối](src/server/db.ts), [danh tính](src/server/identity.ts), [nghiệp vụ](src/server/service.ts) và [runbook](docs/RUNBOOK-098-20261207.md). Tách vai chạy ứng dụng khỏi vai migration và chủ bảng. Giữ cấu hình cục bộ, khóa và bản sao dữ liệu ngoài Git và gói nguồn.

## Lịch sử

| Mốc | Điều đã ghi nhận ở thời điểm đó |
|---|---|
| 08–09/11 · 0.2.0 | Sau [kiểm cục bộ](docs/VERIFICATION-002-20261108.md), backend và PostgreSQL riêng được triển khai. [Ca Telegram ngày 09/11 lúc 09:22](docs/TELEGRAM-GROUP-VERIFICATION-20261109T0922.json) xác nhận ghép, đọc LBRC014 đúng SHA ở kênh được cấp và từ chối ở nhóm khác. Lúc 15:36 có một tài khoản đã ghép, một dự án, một bản đối soát, chưa có việc, bằng chứng hoặc lời mời còn hạn. LBRC014 khi đó chỉ là bản đối soát nguồn. [Luồng truy cập](docs/RESUME-TEAM-ACCESS-20261109.md) · [quan sát](docs/RESUME-SERVER-OBSERVED-20261109.json) · [cài đặt và quay lui đời đầu](docs/DEPLOY-002.md). |
| 10/11 · 0.5.0 | [DELIVERY-005](docs/DELIVERY-005-team-open-20261110.md) ghi mở đăng ký, xét quyền dự án và phân loại phản hồi theo [SPEC-006](docs/SPEC-006-team-registration-feedback.md). |
| Mốc README cũ · 0.6.0 | [SPEC-007](docs/SPEC-007-telegram-account-approval.md) khi đó là ứng viên duyệt tài khoản lần đầu qua Telegram, chưa triển khai ở mốc viết đó. Thẩm quyền hiện hành xem M01 trong sổ. |

[Bản README trước lần cập nhật](https://github.com/liberico-ai/ai-together/blob/103955eca57fea419221c8cbecde30189c048553/README.md) lưu nguyên các chi tiết kỹ thuật, cấu hình chạy và mô tả lịch sử. Các bản kế tiếp được nối theo thời gian ở [lộ trình](docs/IMPLEMENTATION-ROADMAP.md).
