# Xác nhận tiến độ và nghiệm thu nội bộ của BoM

## Cách sử dụng

Từ **Tiến độ và nghiệm thu** ở trang chính hoặc trong BoM, mở `/bom/progress`. Chọn BU, tìm theo STT, mã hoặc người nhận. Bộ lọc chỉ đếm trong BU đang xem. Một việc có thể vừa thiếu hạn vừa chờ mã thẻ. Liên kết dòng gốc dùng để đọc khi đối chiếu.

1. **Xác định nơi nhận kết quả.** Nếu BU giao hoặc nghiệm thu, tra thẻ hiện có và kiểm đúng việc, BU, người nhận. Gắn mã một lần. Cập nhật hạn, tiến độ và kết quả tại LBROS. Màn hình việc cũ và API chặn ghi trạng thái thứ hai cho các việc thuộc tuyến này, kể cả khi còn chờ mã. Không tạo hay tìm thẻ tự động.
2. **Việc Tech nội bộ.** Một ghế BoM ghi nhận kết luận của nhóm trên việc hiện có. Chọn hiện trạng, bước kế tiếp, hạn theo giờ Việt Nam hoặc lý do chưa chốt hạn. Lý do giữ nguyên hạn cũ. Nếu đầu mối cần đối chiếu, dẫn nguồn xác minh. Hồ sơ ưu tiên phải xác nhận người nhận trước khi trình. Đổi người qua phiếu phân công 3/3 như trước. Xác nhận cũ hết hiệu lực sau khi đổi người.
3. **Nghiệm thu nội bộ.** Người trình ghi nguồn ủy quyền, tiêu chí, kết quả kỹ thuật, thử đầu ra và phiên bản. Dùng Git SHA đầy đủ hoặc SHA-256 của gói tài liệu. Hai người ký là hai ghế được chỉ định khác người trình, người thực hiện và người từng tham gia phân công. Khi người làm có ghế BoM, chính người đó có thể trình cho hai ghế còn lại. Thiếu người độc lập thì dừng ở tiến độ, không ký thay.
4. **Quyết định.** Người kiểm kỹ thuật xác nhận trước, người kiểm đầu ra xác nhận sau. Chỉ chốt hoàn thành khi cả hai cùng xác nhận một hồ sơ và phiên bản. Nguồn ghi hoàn thành hoặc ticket đóng chỉ là thông tin đối chiếu. Khi trả lại phải chọn lý do. Lần trình mới có phiên bản mới, chữ ký cũ giữ trong lịch sử. Việc đang trình cần trả lại trước khi chia lại. Không có nút duyệt hàng loạt.
5. **Kiểm biên nhận.** Mỗi lần ghi trả mã biên nhận và số phiên bản. Tải lại khi nhận xung đột. Nếu kết nối gián đoạn, xem biên nhận trước khi thử lại. Dữ liệu không thay đổi khi gửi lại cùng nội dung và khóa trong cùng lần thử.

## Phạm vi và cấu hình

Chỉ kích hoạt sau khi phê duyệt phạm vi danh sách và vai trò ký. Web dùng các bảng và quyền hiện hành. Không thêm migration, tác vụ nền, khóa dịch vụ hay thay đổi bot. Không dùng dữ liệu thật trong repo, bản dựng hoặc kiểm thử.

- Cấu hình riêng máy chủ gồm `LIBETECH_TENANT_ID`, `LIBETECH_BOM_PLAN_FILE` là đường dẫn tuyệt đối đến JSON UTF-8 ngoài web root và `LIBETECH_BOM_PLAN_SHA256` là SHA-256 của đúng tệp. Chỉ tài khoản dịch vụ đọc được tệp. Thiếu cả hai biến danh sách thì không có hàng chờ. Cấu hình dở dang hoặc lệch hash bị từ chối.
- Kiểm bằng `planSchema` trong `src/server/bom-plan.ts`. Dữ liệu chung gồm `sourceId`, `gid`, `sheet`, `observedAt` và `rows`. Mỗi dòng có `stt`, `code`, `titleHash` của tiêu đề đã trim, `bu`, `reported`, `sourceDue`, `priority`, `checkOwner`, `route` và `card`. Không lưu nguyên văn ghi chú, tiêu đề hay nội dung nghiệp vụ trong tệp. Không nhân bản thẻ.
- Đây là ảnh chụp theo thời điểm. Khi nguồn đổi, đối chiếu lại rồi cấp phiên bản tệp và hash mới. Không ghi vào bảng nguồn. Khi đọc kiểm lô đã duyệt, dòng gốc, mã, BU, tiêu đề và quyền hiện tại. Việc ngoài phạm vi sẽ không hiện nên đối chiếu số lượng từng BU bằng ghế có đủ quyền trước khi mở sử dụng.
- Tuyến `lbros` chỉ cho gắn hoặc mở mã. Phần mềm kiểm định dạng và trùng mã trong phạm vi thấy được. Người gắn chịu trách nhiệm mở thẻ kiểm thực tế. Nếu sai mã hoặc phải đổi nơi quản lý sau khi đã ghi, dừng và đối chiếu có phê duyệt. Không xóa biên nhận. Không sao chép trạng thái từ LBROS vào thống kê nội bộ.
- API `GET/POST /api/team/bom/progress` dùng phiên đăng nhập, ghế dự án và liên kết Telegram. POST kiểm Origin, Idempotency-Key, expectedVersion, snapshot và hành động cụ thể. Chỉ cho phép con trỏ bằng chứng GitHub, Drive theo danh sách tên miền hoặc dấu SHA-256. Người ký kiểm nội dung nguồn độc lập. Các URL không được kèm thông tin xác thực, tham số hoặc fragment. Chỉ dùng con trỏ và metadata việc Tech cho phạm vi hạn chế.
- Khi cần dừng sau khi đã bắt đầu, chặn ghi có kiểm soát và giữ nguyên lịch sử, tệp cấu hình cùng hash. Kiểm tra các thẻ chờ mã và hồ sơ đang ký trước khi đổi phiên bản web. Không tự bỏ cấu hình hay hạ về web thiếu khóa ghi trùng.

## Kiểm ngoài production

Chạy `npm run typecheck`, `npm run build` và bộ Vitest theo hướng dẫn PostgreSQL 16 riêng của repo. Các tệp `tests/bom-progress.test.ts`, `tests/bom-cohort.test.tsx`, `tests/slice3-bom-events.test.ts` và `tests/slice3-bom-concurrency.test.ts` dùng dữ liệu giả. Khi nghiệm thu trên web, đối chiếu quyền theo BU, liên kết và mã việc, thử đọc trước khi cho phép BoM thao tác thật. Không ghi thử lên việc thật.
