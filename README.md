# AI Together · LibeTech AI OS

**AI Together gồm web LibeTech AI OS, bot `libetech` và bảng việc Team Tech.** Biên bản P2 ngày 18/12 và biên nhận 19/12 lúc 00:35 ghi web **0.9.8** bổ sung PM `7ce317c8`, migration **034**, cầu nối gửi và nhận **0.3.8**, lịch nhắc riêng **08:30** đã bật. Phát triển trên `libetech-ai-os`. Nhánh `main` giữ ứng dụng lab cũ.

- [Sổ yêu cầu và thiết kế](docs/SO-YEU-CAU-THIET-KE.md) — tìm yêu cầu theo mã, kênh nhận việc, nguồn quyết định, quyền và câu mở. [Nhật ký quyết định](docs/SO-YEU-CAU-THIET-KE.md#quyet-dinh) phân biệt PR ghi quyết định, PR thực hiện và hồ sơ sau merge.
- [Tra quyết định từ kế hoạch cũ](docs/plans/README.md) — đối chiếu theo chủ đề, mã OQ và ngày quyết định khi số dòng hoặc vị trí trong sổ đã thay đổi.
- [Lộ trình](docs/IMPLEMENTATION-ROADMAP.md) — xem từng giai đoạn, bằng chứng còn thiếu và thứ tự làm tiếp.
- [Cách nhận và theo dõi yêu cầu](docs/SO-YEU-CAU-THIET-KE.md#bot) · [Các câu hỏi còn mở](docs/SO-YEU-CAU-THIET-KE.md#cau-mo).

## Đọc đúng trạng thái

PR đồng bộ đợt 1 lấy `7cefa986` trên `libetech-ai-os` làm gốc, đưa P2 `7ce317c8` và bản vá P3 vào hai commit riêng. Chỉ đóng M02 khi PR được gộp. Xem [M02](docs/SO-YEU-CAU-THIET-KE.md#cau-mo).

| Mốc giờ Việt Nam | Bằng chứng | Giới hạn |
|---|---|---|
| 09/12/2026, 20:30 | Biên bản nghiệm thu 0.9.8 ghi đủ 5/5 mục. Cầu nối 0.3.7 tại thời điểm đó. | DELIVERY-028 mô tả gói trước triển khai. Runbook 1.13 có sau nghiệm thu. |
| 18/12, 23:17 và 23:46 | Biên bản P2 ghi phần bổ sung PM, lịch nhắc riêng và cầu nối 0.3.8 ở cả đường gửi lẫn đường nhận. | PR đồng bộ đợt 1 đang chờ kiểm. |
| 19/12, 00:35 | Biên nhận kiểm bản nạp theo tiến trình xác nhận kết nối. | Lượt 08:30 ngày 21/12 có 5/5 biên nhận `delivered` tới 3 người trước 08:45. Kết quả xác nhận kênh đã nhận tin. Sao lưu ngoài máy vẫn tắt. |

## Làm việc với hệ thống

Đăng ký hoặc nhận lời mời, tự đặt mật khẩu, vào phiên tổ chức, lấy mã ghép có hiệu lực năm phút và gửi qua tin riêng với bot. Quyền tra cứu phụ thuộc đồng thời vào tài khoản đã ghép và phạm vi của kênh. Danh tính do hệ thống xác minh. Đăng ký không tự cấp quyền truy cập dự án. Xem [các điểm cần cập nhật về quyền](docs/SO-YEU-CAU-THIET-KE.md#cau-mo).

Yêu cầu Tech đi qua bot. Biên nhận IN cho biết hệ thống đã ghi nhận. Muốn kiểm việc đã tạo, tra tiếp quyết định, mã việc và người thực hiện. Tiến độ nội bộ cập nhật trên bảng AI Together. Việc do BU giao và nghiệm thu cập nhật ở thẻ LBROS, giữ liên kết để tránh nhập hai lần.

## Giới hạn cần biết

- **Nhập lô (CV-02).** Đã có hai lô khác nhau trên hệ thống thật. Ca nhập lại cùng nguồn để kiểm chống trùng mới có bằng chứng trên CSDL thử.
- **Tài liệu (OQ-07).** Trước khi thí điểm bản chuẩn, phải chốt quyền nguồn, chính sách lưu giữ và thử khôi phục thành công chính kho tài liệu.
- **Nháp AI (OQ-14).** Z4 chưa bật. Cần thiết kế và migration riêng cho danh tính chạy AI. Chairman duyệt bảng phân loại dữ liệu theo mô hình và duyệt riêng việc bật Z4.

Xem [điều kiện và nguồn đối chiếu](docs/SO-YEU-CAU-THIET-KE.md#cau-mo).

## Chạy thử cục bộ

Dùng dữ liệu mẫu PGlite và cấu hình demo tách biệt. Không kết nối demo với cơ sở dữ liệu thật.

```sh
npm ci --ignore-scripts
npm run build
npm run start:demo
```

Kiểm mã bằng `npm run typecheck`, `npm test -- --coverage` và `python3 -m unittest discover -s tests -p 'test_bot_bridge.py'`. Kiểm điều kiện của từng bộ thử trước khi dùng PostgreSQL. Các lệnh npm tách chế độ demo và chế độ máy chủ.

Vận hành quản lý riêng cấu hình máy chủ. Tách vai chạy ứng dụng khỏi vai migration và chủ bảng. Giữ cấu hình cục bộ, khóa và bản sao dữ liệu ngoài Git và gói nguồn.

## Lịch sử

| Mốc | Điều đã ghi nhận ở thời điểm đó |
|---|---|
| 08–09/11 · 0.2.0 | Sau kiểm cục bộ, backend và PostgreSQL riêng được triển khai. Ca Telegram ngày 09/11 xác nhận ghép, đọc đúng SHA ở nhóm được cấp và từ chối chéo nhóm. Kết quả này chỉ chứng minh đối soát nguồn. Xem HT-02. |
| 10/11 · 0.5.0 | DELIVERY-005 ghi mở đăng ký, xét quyền dự án và phân loại phản hồi theo SPEC-006. |
| 11/11 · 0.6.0 | README cũ ghi giai đoạn ứng viên. Bản 0.6.0 đã triển khai ngày 11/11. Luồng duyệt tài khoản lần đầu còn chờ người dùng nghiệm thu (UAT) tại mốc đó. Căn cứ — SPEC-007 và DELIVERY-007. Xem M01 về thẩm quyền. |

Xem các mốc phát hành tiếp theo trong [lộ trình](docs/IMPLEMENTATION-ROADMAP.md). Hồ sơ nội bộ giữ bản README trước khi cập nhật.
