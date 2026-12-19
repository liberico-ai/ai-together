# Lộ trình AI Together

**19/12/2026 · Sửa phần kiểm biên nhận diễn tập trước khi xin bật sao lưu ngoài máy.** Biên bản P2 ngày 18/12 và biên nhận 19/12 lúc 00:35 ghi web **0.9.8** bổ sung PM `7ce317c`, migration **034**, cầu nối gửi và nhận **0.3.8**, lịch nhắc riêng **08:30** đã bật. Mã đang chạy chưa có trên nhánh `libetech-ai-os` tại `103955ec` (migration 033, cầu nối 0.3.7).

[Sổ yêu cầu và thiết kế](SO-YEU-CAU-THIET-KE.md) là nơi tra mã yêu cầu, nguồn, quyết định và các chỗ chưa thống nhất. Các mốc dưới đây dùng giờ Việt Nam. Phiên bản ghi trong hồ sơ phát hành chỉ xác nhận phạm vi gói cho đến khi có biên nhận vận hành.

## Thứ tự làm tiếp

| Thứ tự | Việc và điều kiện bắt đầu | Bằng chứng hoàn tất | Căn cứ |
|---|---|---|---|
| 1 | PR riêng cho **VH-06**. Chỉ sửa diễn tập và thử với dữ liệu giả. Giữ nguyên bản V4. | Hoàn thiện kiểm biên nhận diễn tập trước khi bật sao lưu ngoài máy. Kiểm ở hai đầu với dữ liệu giả trên PostgreSQL 16. Cần biên nhận đạt 2/2 ca và kết quả kiểm độc lập đúng head. | Chairman 18/12 16:44, quyết định tách PR sửa diễn tập trước khi bật |
| 2 | **VH-05, OQ-72** chỉ sau khi PR nhỏ được gộp, Cowork cập nhật đề bật và Chairman duyệt riêng. Giữ sao lưu tại chỗ. | Hai lượt kéo tự động liên tiếp đúng hạn trên hai bản sao khác nhau, từng lượt có ACK khớp SHA-256. Cần một lần diễn tập PostgreSQL 16 có ACK khớp SHA-256, khớp 81 bảng, còn 0 CSDL tạm. Kiểm cả trạng thái xanh và đỏ trên trang vận hành. Codex đối chiếu, Cowork kiểm độc lập, Chairman chốt. | OQ-72, tiêu chí diễn tập |
| Song song theo lịch | **CV-05 và CV-06** đối chiếu lượt 08:30 ngày 21/12 trên toàn bộ lô tháng 12 theo miền, người nhận và điều kiện miễn nhắc. | Ghi bằng chứng giao, lỗi, lý do giữ, miễn hoặc chờ. Không gửi thủ công. Kênh nhận tin chưa chứng minh người đã đọc. | Biên bản P2 ngày 18/12, [sổ §3](SO-YEU-CAU-THIET-KE.md#bot) |
| Trước khi dựng lại | **M02** tìm hoặc mở PR đưa bản P2 `7ce317c`, migration 034 và cầu nối 0.3.8 vào `libetech-ai-os` sau khi đối chiếu mã. | Khớp cây phát hành, mã băm, thứ tự migration và biên nhận của hai thành phần. Kiểm hồi quy trên bản cách ly và xin duyệt riêng trước khi gộp. | [M02](SO-YEU-CAU-THIET-KE.md#cau-mo), biên bản P2 |
| Trước khi sửa quyền | **HT-04, M01** lập ma trận quyền theo thao tác. Theo chỉ đạo Chairman 18/12 12:23, bỏ vai BoM Tech khỏi các bước duyệt. Dự thảo quy chế BoM Tech chưa ký. | Chairman chốt phạm vi xác nhận tiến độ, thẩm quyền thay thế và quyền xem. Thử ca được phép và bị từ chối trên web và bot. Giữ lịch sử. | Chairman 18/12 12:23, M01 |
| Trước khi mở rộng | **BT-03, BT-05, TL-04** kiểm riêng điều kiện thu tin nhóm, lịch nhóm và quyền nháp AI. | EV-12 và EV-13 có chứng cứ, kênh được duyệt, thử chống gửi nhầm. Với Z4, kiểm nguồn, miền, quyền, độ mới của nháp và luồng bị giữ. Cần thiết kế và migration riêng cho danh tính chạy AI, bảng phân loại dữ liệu theo từng mô hình do Chairman duyệt và quyết định riêng của Chairman cho phép bật Z4. | BT-03, BT-05, OQ-59, DELIVERY-025, OQ-14 |
| Kế tiếp theo phạm vi | **VH-01–04** rà OQ-64, 69–71, quyền xem trạng thái, biên nhận theo lịch, bản nâng cấp và quay lui. | Từng câu có người quyết, kết quả kiểm đúng môi trường, phiên bản và đường quay lui. Ghi riêng phần sửa sau đợt nghiệm thu cũ. | DELIVERY-028, runbook 1.13 |
| Trước khi đổi nguồn | **OQ-09** · đường nhận tin và chủ trạng thái ticket. | Chứng minh cùng một tin nhóm đến cả cầu nối AI OS và plugin priority1 trên đường nhận thật. Đối soát thủ công inbox với sổ ticket thật qua hai bản kê do mỗi bên tự xuất. Giữ nguyên priority1 và dừng chờ Chairman khi chưa đủ bằng chứng. | OQ-09, OQ-26 |
| Chốt bằng chứng còn thiếu | **N2 và khóa 023** · ghi riêng kết quả nhận tin và thời gian giữ khóa. | N2 cần biên nhận trên gateway thật cho biết tin gặp lỗi khóa được thử lại hay bị mất. Cần mốc lấy và thả khóa của 023 để kiểm ngưỡng giữ khóa dưới 500 ms. Số đo 520 ms là thời gian toàn lệnh. Việc đánh số đủ hai bản tin cũ chưa chứng minh thời gian giữ khóa. | DELIVERY-018, biên nhận 0.9.0 và 0.9.1 |

## Mỗi giai đoạn đã đến đâu?

Tên **P1, P2 tháng 12** trong biên bản PM lần lượt chỉ cập nhật tiến độ hai bước và nhắc việc chủ động. **P2 trong kế hoạch PM/BA tháng 11** chỉ tích hợp Dev Factory. Giữ hai cách gọi tách biệt khi đọc các bản cũ.

| Giai đoạn gốc | Đã có bằng chứng | Còn thiếu để nghiệm thu trọn giai đoạn |
|---|---|---|
| 0 · Nền cục bộ | Web, dữ liệu mẫu bền, quyền, việc, bằng chứng và nhật ký. Kiểm ngày 08/11. | Kiểm lại hồi quy khi thay đổi quyền. Kết quả demo giới hạn ở dữ liệu mẫu. |
| 1 · Nền dùng thật | PostgreSQL, tài khoản, phiên, ghép Telegram, đăng ký, phản hồi và danh mục dự án. DELIVERY-005 và DELIVERY-008. V4 có biên bản phục hồi 13/12. | Cập nhật phân quyền M01 và khép OQ-72 theo tiêu chí riêng. |
| 2A · Tích hợp nguồn và bot | Ca đối soát Telegram đọc đúng SHA và từ chối chéo nhóm. Đã có IN, outbox, tạo yêu cầu và nhập lô. HT-02, DEPLOY-004 và DELIVERY-023. | Khép OQ-09, BT-02 và CV-01. CV-02 còn thiếu biên nhận chống trùng khi nhập lại cùng nguồn trên hệ thống thật. Kiểm loại sự kiện và người nhận. Không chuyển bản đối soát thành nghiệm thu. Xác nhận thẻ còn thiếu, tránh cập nhật hai nguồn. |
| 2B · Điểm và dashboard | SPEC-003 và kiểm ban đầu có thước đo và màn hình. | Rà độ phủ, công thức, kỳ, quyền xem và khả năng giải thích từ cùng bằng chứng. Phê chuẩn riêng trước mọi mục đích KPI hoặc lương. |
| 3 · Vận hành dịch vụ | Bản 0.9.8 có kiểm trước cài, quan sát gateway, outbox, sao lưu và phục hồi cục bộ. | Kiểm sao lưu ngoài máy, phục hồi lược đồ cũ, dịch vụ và bảo trì. Theo dõi riêng các sổ vận hành và màn hình quản trị trong [GV-11](#gv-11). |
| 4 · Dev Factory | SPEC-008 và SPEC-009 xác định hướng. Chưa rõ nguồn chứng minh kết nối thật. | Hợp đồng sự kiện, chữ ký, xử lý lặp và đường truy một việc từ yêu cầu qua build, kiểm thử, nghiệm thu, phát hành đến bản chạy. |
| 5 · AI hỗ trợ | Sáu hợp đồng kỹ năng và đánh giá mẫu. PM tháng 12 đã phân tích theo quy tắc trên dữ liệu vận hành. | Đối chiếu giao tin PM. Kiểm nguồn, quyền, độ mới và đủ điều kiện OQ-14 trước khi mở nháp AI. Không tự thay phân công, điểm hay lương. |

## Các lát PM/BA và tài liệu

| Lát | Trạng thái theo hồ sơ | Mốc kiểm còn lại |
|---|---|---|
| P1.0 · Sổ dự án và tài liệu | DELIVERY-010 ghi mã 013–015, nguồn chính, quyền và bản sửa. | Theo OQ-07, trước khi thí điểm phải chốt quyền nguồn và chính sách lưu giữ, có ít nhất một lần thử khôi phục kho bản chuẩn đạt. Khi chưa đủ, không đóng băng, tải lên hoặc duyệt bản chuẩn thật. Tách bản chuẩn khỏi nháp cho hai ca mẫu theo kế hoạch gốc. |
| P1.1 · Inbox và outbox | DELIVERY-011 ghi migration 016–018. DEPLOY-004 và biên nhận 0.9.0 ghi ca thật. | Tách biên nhận, phân loại, tạo việc, từ chối và gửi lặp. Kiểm song song với priority1 và đối soát sổ thật theo OQ-09. Nhóm chung giữ tắt. |
| P1.2 · Rà tài liệu và kỹ năng | DELIVERY-012 có migration 019–021 và sáu kỹ năng. Sau đó bổ sung quyết định và thứ tự bản sửa 022–023. | Quyền theo bản sửa, thay đổi nguồn và phụ thuộc. Còn thiếu biên nhận N2 và số đo giữ khóa 023. Z4 chưa bật. Kiểm đủ điều kiện OQ-14 trước khi nối mô hình. |
| P1.3 · Công bố và tra cứu | Có thiết kế chia sẻ và dashboard. Chưa rõ nguồn xác nhận hoàn tất toàn luồng. | Chỉ công bố sau khi đạt OQ-07. Kiểm đúng người, đúng bản chuẩn, hiệu lực thu hồi và thông tin hiển thị. |
| P1 mở rộng · Điều hành | PM tháng 12 cung cấp tiến độ, cảnh báo và đề xuất. | Áp OQ-18 và OQ-19 cho lát 5 vận hành. Chốt riêng các gói sự cố, năng lực đội, khám phá sản phẩm, chi phí, SLA và điểm giải trình theo SPEC-008. |
| P2 · Dev Factory | Giữ ở giai đoạn 4. | Nhận bằng chứng đã xác minh về đúng bản việc và cập nhật tài liệu qua vòng rà soát. |

## Dấu mốc phát hành

| Thời điểm 2026 | Điều có thể xác nhận |
|---|---|
| 08–11/11 | Từ demo đến tài khoản và bot pilot, mở đăng ký 0.5.0. Bản 0.6.0 đã triển khai ngày 11/11. Luồng duyệt tài khoản lần đầu còn chờ người dùng nghiệm thu (UAT) tại mốc đó. Xem SPEC-007 và DELIVERY-007. Tiếp theo là danh mục 0.7.0 rồi 0.7.1 theo DELIVERY-008. [README](../README.md) giữ bối cảnh từng mốc. |
| 18–23/11 | 0.8.0 chạy từ nhánh phát hành PM, cầu nối 0.3.2. DELIVERY-020 đối chiếu bảy commit chuyển sang nhánh sản phẩm, có hai commit hồ sơ gộp. 0.9.0 thêm 022–023, biên nhận 0.9.0 nội bộ xác nhận triển khai. |
| 25–27/11 | 0.9.1–0.9.2 mở tạo việc và nhập lô. 0.9.3–0.9.4 bổ sung trả lời, liên kết và lịch nhóm. 0.9.5–0.9.7 sửa SQL, lỗi migration và bố cục nhập. Xem DELIVERY-022–027, PR #55 và biên nhận 0.9.1, 0.9.2. Chưa có bằng chứng từng phiên bản trung gian đều được cài độc lập. |
| 09–13/12 | 0.9.8 đạt 5/5, sau đó kiểm proxy và phục hồi tự động đủ bảng. Runbook, biên bản phục hồi 13/12. |
| 17–19/12 | #83 thay phương án cũ của OQ-72. P1 và P2 tháng 12 trên nền 0.9.8 có biên bản riêng. [Sổ §5](SO-YEU-CAU-THIET-KE.md#cau-mo) ghi chỗ lệch giữa nhánh và thực tế. |

## Căn cứ giữ lại

Hồ sơ nội bộ giữ bản kế hoạch gốc và các hạng mục mở rộng. Ưu tiên tài liệu và quản lý dự án trước tích hợp Factory. Kế thừa mô hình dự án, hoạt động, tài liệu, cách ghi nguồn và giải thích điểm. Chưa có bằng chứng lab đã dừng hoặc mất dữ liệu. Muốn chuyển nguồn phải có ánh xạ, đối soát, chủ dữ liệu và đường quay lui.

Các hướng tài sản, trực vận hành, hợp đồng, SSO/MFA, kiểm tải và kiểm an toàn độc lập vẫn cần phạm vi và tiêu chí riêng.

## Điều kiện đưa bản mới vào dùng

Đối chiếu SPEC-002 và kế hoạch gốc. Ghi môi trường, phiên bản, người xác nhận và kết quả cho từng bước. Đây là tiêu chí kiểm lại khi phát hành.

1. Chốt chủ kho mã và quyết định kiến trúc. Rà cây tệp, lịch sử và phạm vi được công khai trước khi đẩy.
2. Tách demo. Kiểm lời mời, đăng nhập, giới hạn lần thử đăng nhập, phiên, thu hồi, quyền dự án, TLS và CSP nonce.
3. Trên PostgreSQL, tách vai migration, runtime và projector. Kiểm RLS theo giao dịch, truy vấn có tham số, chỉ mục và phân trang.
4. Vận hành quản lý bí mật ngoài kho mã, dữ liệu thử, trò chuyện và nhật ký.
5. Thử sao lưu, phục hồi và quay lui. Kiểm riêng kho bản chuẩn theo OQ-07. Biên nhận phục hồi CSDL V4 chưa đủ cho bước này. Đối chiếu thời hạn lưu, xuất nhật ký kiểm toán và mã truy vết lỗi.
6. Thử tách tổ chức, dự án, thao tác, xuất dữ liệu và thông báo. Ghi riêng kết quả PGlite, PostgreSQL và Telegram.
7. Đối soát đúng SHA và nguồn. Người được cấp quyền tự kiểm bằng danh tính của mình và xác nhận UAT.
8. Kiểm hai dashboard trên dữ liệu mẫu và bản đối soát. Tách duyệt tính năng, công thức điểm và mục đích dùng cho KPI hoặc lương.

Căn cứ — SPEC-002 và lộ trình gốc, phần điều kiện đưa vào dùng.

<a id="gv-11"></a>
## GV-11 thay đổi phạm vi V3 và V4 như thế nào?

| Lát | Đề ngày 28/11 | Phạm vi trong 0.9.8 | Phần chưa có đủ bằng chứng nghiệm thu |
|---|---|---|---|
| V3 | Sổ phát hành, sao lưu, sự cố và thay đổi | Đề 05/12 yêu cầu cung cấp số đo gateway, cầu nối và outbox, sửa kiểm tra lịch nhắc. | Cần kiểm bốn sổ, quyền ghi qua web và công cụ vận hành, nhập biên bản cũ và lưu lịch sử chỉ cho phép ghi thêm. |
| V4 | Quản trị qua giao diện thay thao tác SQL thủ công | Đề 07/12 yêu cầu sao lưu CSDL hằng ngày và thử phục hồi hằng tuần có biên nhận. | Cần kiểm màn hình quản lý nhân sự, ghế quản trị và dự án, người nhận nhắc và chuỗi họp. Chốt quyền theo M01, lưu vết từng thay đổi. |

**OQ-18** giữ lát 5 ở bước soạn SPEC-010 và ADR-003. Chỉ lập trình khi đã hoàn tất thí điểm, đã duyệt cả hai tài liệu và đã có các chức năng cần thiết của lát 2–4.

**OQ-19** yêu cầu SPEC-010 xác định dịch vụ trong phạm vi và nguồn quan sát độc lập để xác minh phiên bản đang chạy. Trạng thái do dịch vụ tự báo chỉ là thông tin tham khảo.

Căn cứ — đề GV-11 ngày 28/11, các đề V3 ngày 05/12 và V4 ngày 07/12, DELIVERY-028, OQ-18, OQ-19 và SLICE-BRIEFS.
