# Sổ yêu cầu và thiết kế AI Together

**AI Together là hệ vận hành, quản lý và sản xuất của LibeTech.** Biên bản P2 ngày 18/12 và biên nhận 19/12 lúc 00:35 ghi web **0.9.8** bổ sung PM `7ce317c8`, migration **034**, cầu nối gửi và nhận **0.3.8**, lịch nhắc riêng **08:30** đã bật. PR đồng bộ đợt 1 lấy `7cefa986` trên `libetech-ai-os` làm gốc, đưa P2 `7ce317c8` và bản vá P3 vào hai commit riêng. Chỉ đóng M02 khi PR được gộp. Lượt 21/12 có biên nhận giao theo M04. Sao lưu ngoài máy chưa bật.

Version **0.1** · lần sửa 6 · 26/12/2026 · giờ Việt Nam · mốc mã nguồn `b89f6765` trên `libetech-ai-os`.

**Giữ sổ** — Cowork. **Quyết định** — Chairman. **Biên soạn** — Codex. Bản công khai chỉ ghi mã tham chiếu và tóm tắt. Dẫn chứng chi tiết nằm trong hồ sơ nội bộ.

Căn cứ phạm vi và phân công — Chairman 19/12/2026 lúc 07:35 và 07:37.

[Phạm vi](#pham-vi) · [Yêu cầu](#yeu-cau) · [Bot](#bot) · [Quyết định](#quyet-dinh) · [Câu mở](#cau-mo) · [Nguồn](#nguon) · [Lộ trình](IMPLEMENTATION-ROADMAP.md)

<a id="pham-vi"></a>
## 1. Ba phần cùng một hệ

| Phần | Trách nhiệm | Nơi kiểm |
|---|---|---|
| LibeTech AI OS | Web, tài khoản, phiên, phân quyền, dịch vụ nghiệp vụ, PostgreSQL và quan sát vận hành | Nhánh `libetech-ai-os`, ADR-002 |
| Bot `libetech` | Tiếp nhận theo kênh, tra cứu có quyền, chuyển biên nhận và nhắc việc | Cầu nối, cổng web và sáu kỹ năng ở §3 |
| Bảng việc AI Together | Theo dõi việc nội bộ Tech từ yêu cầu đến bằng chứng, tiến độ và nghiệm thu. Mỗi việc có một nơi cập nhật | SPEC-008, QĐ-20261210-01 |

Nhánh `main` giữ ứng dụng AiTogether gốc ở lab, ngoài phạm vi phát triển của sổ. Quan hệ với LBROS, Hermes và BTNET Core tra trong tài liệu kiến trúc nội bộ §8a theo QĐ-20261206-02.

**Thẩm quyền ngày 26/12/2026.** M01 thay chỉ đạo 18/12 đối với bốn thao tác dưới đây. Đây là thiết kế trong nhánh thay đổi, chưa triển khai. Quy tắc ký và nghiệm thu tài liệu, công việc và quyền ghi thẻ nghiệp vụ giữ nguyên.

| Thao tác | Ai quyết định | Kết quả |
|---|---|---|
| Cấp tài khoản hoặc cấp lại lời mời | Chairman hoặc một ghế BoM duyệt tài khoản còn hoạt động, đã ghép Telegram và đủ phạm vi dự án | Chọn quyền cho người khác rồi cấp ngay. Liên kết dùng một lần trong 24 giờ chỉ hiện cho người phát hành. |
| Đổi quyền dự án | Một người như trên, trong phạm vi cả trước lẫn sau | Người duyệt tự trình thì áp cùng giao dịch. Quyền duyệt tài liệu chỉ cấp cho tài khoản đã kích hoạt. Giữ quy tắc riêng của điều phối ở OQ-35. |
| Chuyển người thực hiện | Một ghế BoM của chính dự án, còn hiệu lực và đã ghép Telegram | Áp khi gửi, đối chiếu nguồn và phiên bản, lưu biên nhận. |
| Tạo việc | BoM Tech hoặc ghế dự án tạo trực tiếp. Thành viên khác gửi yêu cầu | Một BoM duyệt yêu cầu của thành viên khác. Lô nhập vẫn kiểm riêng từng dòng. |

Không tự duyệt tài khoản, tự mở quyền dự án hoặc tự nghiệm thu. BoM không sửa quản trị hệ thống. Một người đủ điều kiện có thể từ chối phiếu còn chờ. Phiếu cũ giữ nguyên trạng thái và lịch sử khi nâng cấp. Phải có quyết định mới trước khi áp. Xem [OQ-29](OPEN-QUESTIONS.md#oq-29) và [OQ-60](OPEN-QUESTIONS.md#duyet-giao-viec).

<a id="yeu-cau"></a>
## 2. Yêu cầu hiện hành

**Cách đọc.** “đã chạy” chỉ xác nhận thao tác và thời điểm nêu trong nguồn. “đã có mã chưa bật” cần bước kích hoạt riêng. “đang làm” gồm phần còn thiếu nghiệm thu. “chờ quyết” cần xác nhận thẩm quyền hoặc phạm vi. “bỏ” giữ lại để tránh áp dụng lại quyết định cũ. Bản trong cột cuối là bản mã, bản chạy hoặc mốc thiết kế để truy vết. Cùng một mã có cùng yêu cầu, trạng thái và mốc ở cả hai bản. Phạm vi kiểm được ghi riêng dưới bảng. Các mục lược khỏi bản công khai giữ nguyên số ở bản nội bộ.

Các mã SPEC, ADR, DELIVERY, DEPLOY và OQ chỉ hồ sơ tương ứng. Nguồn kiểm ngoài kho ghi theo tên ca hoặc ngày. Cowork giữ bản đối chiếu chi tiết. Một số quyết định và câu mở chỉ lưu nội bộ. Mã đã lược không cấp lại. Các dòng Q và M trong sổ này lần lượt ghi quyết định và điểm cần đối chiếu.

| Mã | Yêu cầu | Nguồn | Trạng thái | Bản hoặc mốc |
|---|---|---|---|---|
| HT-01 | Tách tài khoản tổ chức, phiên đăng nhập, phạm vi dự án và quyền dịch vụ trên PostgreSQL. | SPEC-002, DELIVERY-005 | đã chạy | 0.2.0 → 0.5.0 |
| HT-02 | Ghép Telegram qua tin riêng, kiểm đúng SHA và từ chối ở nhóm ngoài phạm vi. | Kiểm Telegram 09/11 · ghép, SHA, từ chối chéo nhóm | đã chạy | 0.2.0, ca thử 09/11 |
| HT-03 | Cho thành viên đề nghị đăng ký, báo lỗi hoặc sáng kiến và theo dõi xử lý theo dự án. | SPEC-006, DELIVERY-005 | đã chạy | 0.5.0 |
| HT-04 | Duyệt tài khoản và quyền theo phạm vi. Tạo và chia lại việc theo ghế hợp lệ. | Chairman 26/12/2026, M01 | đã có trong mã, chưa triển khai | 035 |
| HT-05 | Tách quyền theo miền báo cáo, dự án, tài khoản và kênh. Thiếu căn cứ thì đóng quyền đọc. | ADR-002, OQ-45–46, OQ-53–56 | đang làm | P1.0–P1.2 |
| TL-01 | Mỗi dự án có sổ tài liệu, chủ sở hữu, nguồn chính, bản sửa và mẫu T0–T6. | SPEC-009, DELIVERY-010, quyết định về mẫu T0–T6 | đang làm | P1.0, 013–015 |
| TL-02 | Kiểm đúng bản sửa, tách người trình và người có quyền quyết định, truy lại lịch sử. | DELIVERY-012, OQ-31–35 | đang làm | P1.2, 019–021 |
| TL-03 | Theo dõi phụ thuộc và đánh dấu nháp cũ khi nguồn đổi, kiểm lại quyền lúc mở. | OQ-45–46, OQ-53–56, DELIVERY-015 | đang làm | 0.9.0 |
| TL-04 | Cho sáu kỹ năng soạn đề xuất có nguồn trong Z4, không tự ghi kết quả nghiệp vụ. | SPEC-009, DELIVERY-012, OQ-14 | đã có mã chưa bật | P1.2 |
| TL-05 | Chia sẻ bản được phép xem và tra ngược về nguồn, đúng phiên bản và người nhận. | SPEC-009, lộ trình gốc, OQ-07 | đang làm | P1.3 |
| BT-01 | Ghi tin hợp lệ thành ứng viên, chống lặp, trả mã IN và theo dõi biên nhận. | DEPLOY-004, biên nhận 0.9.0 | đã chạy | 0.8.0 → 0.9.0 |
| BT-02 | Chỉ tiếp nhận từ kênh được phép, từ chối khi ánh xạ dự án mơ hồ. | OQ-27, kiểm tuyến DEPLOY-004 | đang làm | 0.8.0 · còn thiếu ca nhiều dự án |
| BT-03 | Giữ tiếp nhận nhóm chung tắt tới khi xác minh cách lưu nội dung và quyền nhận tin. | Quy trình nhóm chung, M03 | đã có mã chưa bật | 0.9.1 trở đi |
| BT-04 | Gỡ riêng liên kết tin–việc sai, để lại lý do và giữ các liên kết khác. | DELIVERY-024, biên nhận B6 ngày 28/11 | đã chạy | B6 ngày 28/11 |
| BT-05 | Nhắc theo ngữ cảnh nhóm đủ quyền, loại bản tin cũ và giữ lịch thay đổi có căn cứ. | DELIVERY-025, kiểm lịch 14/12 | đã có mã chưa bật | 0.9.4, 031 |
| BT-06 | Phản hồi theo đúng luồng, xử lý tệp và che phần ghi chú bị giới hạn khi tra cứu. | DELIVERY-024, Q21 | đang làm | 0.9.3 |
| CV-01 | Cho thành viên Tech lập yêu cầu ở mọi dự án và chọn người thực hiện thuộc danh sách hợp lệ. | DELIVERY-022–023, biên nhận 0.9.2 | đang làm | 0.9.2 · CSDL thử |
| CV-02 | Xem trước và xác nhận nhập lô, giữ nguyên bảng nguồn. Nhập lại cùng mã việc và tham chiếu nguồn không được tạo thêm yêu cầu. | Biên nhận 0.9.2, Q20, DELIVERY-022 | đang làm | 0.9.2 → 0.9.7 · nhập lại chỉ kiểm trên CSDL thử |
| CV-03 | Phân biệt mã việc chính với mã tham chiếu khi tách dòng và khi nhập lại. | DELIVERY-027, biên nhận 0.9.2 | đã chạy | Bản vá 0.9.2, đóng gói 0.9.7 |
| CV-04 | Cung cấp luồng xác nhận tiến độ và nghiệm thu hai bước cho bảng Tech, mỗi việc cập nhật một nơi. | QĐ-20261210-01, biên bản tiến độ 18/12, M01 | đã chạy | P1 tháng 12, luồng hai bước |
| CV-05 | Đối chiếu toàn bộ lô việc Team Tech tháng 12 theo miền báo cáo, xác định việc chậm, thiếu hạn hoặc thiếu dẫn chiếu. | Biên bản P2 ngày 18/12 | đã chạy | 0.9.8 + 034 |
| CV-06 | Nhắc riêng đúng người, đối chiếu từng biên nhận giao và đề xuất điều phối, giữ nguyên người được giao. | Biên bản P2 ngày 18/12, biên nhận 21/12, M04 | đã chạy | P2 tháng 12, 0.3.8 |
| CV-07 | Truy cùng bằng chứng từ dashboard dự án và nhân sự, giải thích công thức từng kỳ. | SPEC-003, lộ trình gốc | đang làm | 2B |
| CV-08 | Chốt công thức, phạm vi xem và mục đích trước khi dùng điểm cho KPI hoặc lương. | SPEC-003, lộ trình gốc | chờ quyết | 2B |
| CV-09 | Xác định phạm vi quản lý sự cố, năng lực đội, chi phí, dịch vụ và bảo trì. | SPEC-008, lộ trình gốc | chờ quyết | PM mở rộng |
| CV-10 | Liên kết Dev Factory theo hợp đồng, trả bằng chứng build, kiểm thử, phát hành và cập nhật tài liệu. | SPEC-009, lộ trình gốc | chờ quyết | giai đoạn 4 |
| VH-01 | Kiểm danh tính chạy, quyền đọc, bản plugin thắng khi trùng và chỗ đặt bản sao trước khi cài. | Biên bản triển khai 09/12 lần 2, bước 2.2 và 6.4 | đã chạy | 0.9.8 V1 |
| VH-02 | Quan sát từng gateway, bản cầu nối đang nạp và outbox, chỉ tính đạt khi đúng từng phần. | Biên bản P2 ngày 18–19/12 | đã chạy | 0.9.8 V2–V3 |
| VH-03 | Kiểm đúng bản web qua health, chặn bridge trên đường công khai, giữ bằng chứng khi quay lui. | RUNBOOK-098, PR #76–77 | đã chạy | 0.9.8, §4.6b |
| VH-04 | Giữ bảy bản cục bộ, tự thử phục hồi, đối chiếu hàm băm, số bảng và cơ sở dữ liệu tạm. | Kiểm phục hồi cục bộ 13/12 | đã chạy | 0.9.8 V4 |
| VH-05 | Kéo bản V4 ngoài máy qua kênh được phép và xác nhận bằng biên nhận khớp SHA-256. | OQ-72, PR #83 | đã có mã chưa bật | OQ-72 |
| VH-06 | Hoàn thiện kiểm biên nhận diễn tập trước khi bật sao lưu ngoài máy. | Chairman 18/12 16:44, quyết định tách PR sửa diễn tập trước khi bật | đã có mã chưa bật | Đã hoàn tất ở PR #90 |
| VH-07 | Ngừng quy trình cũ gồm mã hóa bằng age và lưu khóa giải mã. | Chairman 18/12 14:11, OQ-72, PR #83 | bỏ | thay #80–81 |

### Phạm vi đã kiểm

| Ca | Bằng chứng và giới hạn |
|---|---|
| **BT-02** | Đợt thử đã kiểm một tuyến được phép và một tuyến bị loại. Cần thử kênh có nhiều dự án để xác minh hệ thống dừng khi chưa chọn được một dự án. |
| **CV-01** | CSDL thử đã có ca chọn người nhận. Chưa chứng minh thành viên tạo việc thật ở mọi dự án. |
| **CV-02** | Biên nhận trên hệ thống thật xác nhận bước xem trước và hai lô nhập khác nhau. Trên PGlite, lần nhập lại cùng nguồn tạo 0 yêu cầu mới. Chưa có biên nhận nghiệm thu chống trùng khi nhập lại cùng nguồn trên hệ thống thật. |
| **CV-03** | Bản vá 0.9.2 đã tách mã chính và mã tham chiếu trên hai dòng liên quan. Gói 0.9.7 đưa thay đổi vào mã phát hành. |
| **CV-04** | Đã mở luồng hai bước. Trạng thái này chỉ xác nhận luồng đã chạy. Phải kiểm chữ ký và bằng chứng cho từng việc. |
| **CV-05 và CV-06** | Đã đối soát toàn bộ lô tháng 12. Lượt 08:30 ngày 21/12 có 5/5 biên nhận `delivered` tới 3 người trước 08:45. Kết quả xác nhận kênh đã nhận tin. Mỗi người chỉ cập nhật tại nguồn của việc. |
| **VH-01 và VH-04** | Đã kiểm trước cài ngày 09/12 và phục hồi cục bộ tự chạy ngày 13/12. Phục hồi ngoài máy có tiêu chí riêng tại OQ-72. |

<a id="bot"></a>
## 3. Bot libetech

**Đầu vào.** Yêu cầu Tech qua bot `libetech` theo QĐ-20261206-06. Việc nội bộ Tech cập nhật tại bảng AI Together. Việc do BU giao và nghiệm thu cập nhật trên thẻ LBROS theo QĐ-20261210-01. Khi có cả hai hồ sơ, lưu dẫn chiếu. Nếu chưa biết thẻ tương ứng, đánh dấu thiếu mã để đối soát, tránh tạo bản thứ hai.

**Bản nào đang chạy?** Theo biên nhận 19/12 lúc 00:35, hồ sơ Hermes `libetech` dùng cầu nối `libetech-ai-os-bridge` 0.3.8 ở cả đường gửi và nhận. Cổng web khai 0.1.0 trong mã. Chưa rõ nguồn xác nhận phiên bản cổng web đang nạp.

### Từ tin đến kết quả

1. Kiểm kênh, người gửi, quyền và dự án. Ghi ứng viên một lần theo định danh sự kiện. Mã **IN** chứng minh đã ghi nhận. Outbox theo dõi riêng kết quả giao biên nhận.
2. Người được phép phân loại, xác nhận và chọn hệ thống đích. Nối với việc có sẵn hoặc lập yêu cầu việc **WR**. Truy được nguồn, phiên bản, người thao tác và lý do gỡ liên kết.
3. Kiểm quyết định hợp lệ rồi tra **việc đã tạo** và người được giao. Chỉ có IN, tin trả lời hoặc WR chưa đủ chứng minh đã tạo việc. Thiếu thẩm quyền rõ ràng thì giữ trạng thái chờ ở sổ.
4. Chủ việc cập nhật tiến độ tại nguồn. Đối chiếu phiên bản bàn giao, bằng chứng kỹ thuật và kết quả nghiệm thu nghiệp vụ riêng. Không suy ra nghiệm thu từ trạng thái đóng ticket.
5. Đến lịch, đối chiếu việc thuộc diện nhắc với người nhận và kết quả từng lần gửi. Phân biệt được miễn nhắc, bị giữ, đang chờ, lỗi và `delivered`. Trạng thái cuối này chỉ chứng minh kênh đã nhận tin, chưa xác nhận người đã đọc.

Căn cứ — Quy tắc kênh, DELIVERY-024, QĐ-20261210-01 và biên bản P2 ngày 18/12. Xem M01 về thẩm quyền.

| Kênh | Phạm vi và quy tắc | Giới hạn |
|---|---|---|
| LibeAI | Ghi ứng viên ở dự án duy nhất đã cấu hình, trả mã IN cho tin gọi bot, tra theo quyền | Quy tắc yêu cầu dừng nếu chưa xác định được dự án. Ca nhiều dự án còn mở ở BT-02 |
| Dragon Forge | Giữ hai bot cùng hoạt động. Tiếp nhận chung tắt theo M03. | Cần kiểm điều kiện lưu tin và quyền nhận trước khi mở. |
| Libe – Xeca và nhóm chưa cấp | Từ chối đọc và tiếp nhận ở cấu hình pilot | Không suy quyền từ tên nhóm hoặc danh tính ở nhóm khác |
| Tin riêng | Ghép tài khoản, tra đúng SHA trong dự án có quyền, xem trả lời cá nhân và nhận nhắc đủ điều kiện | Tin riêng không mở rộng phạm vi của nhóm. Tra M01 về thẩm quyền. |

### Quyền và kỹ năng

| Thành phần | Đọc | Ghi có giới hạn |
|---|---|---|
| Cổng web và tra cứu | Phiên hợp lệ, quyền người đã ghép giao với phạm vi chat. Kiểm chính xác SHA | Ghép danh tính qua mã ngắn hạn. Tra cứu không sửa việc |
| Tiếp nhận | Sự kiện do gateway cung cấp, danh sách kênh được phép và chính sách trích đoạn | Ghi vào inbox qua danh tính máy tiếp nhận riêng, giữ nguồn và xử lý lặp |
| Chuyển tin | Outbox và đích hợp lệ qua danh tính máy gửi riêng | Ghi biên nhận, lỗi hoặc chờ thử lại. Không tự quyết định hay nghiệm thu |
| Trợ lý PM/BA | Chỉ lấy ngữ cảnh và bản sửa được phép | Z4 chưa bật. Chỉ soạn nháp sau khi đủ điều kiện OQ-14 và các kiểm tra tại mục 5. Không tự xuất bản. |

Ba danh tính máy cho tra cứu, tiếp nhận và chuyển tin tách quyền. Hệ thống xác minh danh tính và phạm vi. Căn cứ — ADR-002 và hợp đồng cầu nối.

Sáu kỹ năng có manifest và hợp đồng theo SPEC-009. `intake-analyst` tách yêu cầu, `ba-elicitation` tìm điểm phải hỏi, `pm-planning` đề xuất kế hoạch, `technical-writer` soạn tài liệu, `doc-reviewer` rà đúng bản sửa, `release-librarian` đối chiếu hồ sơ phát hành. DELIVERY-012 ghi kiểm thử với đầu vào mẫu.

<a id="quyet-dinh"></a>
## 4. Quyết định và thay đổi sau SPEC/ADR

Nhật ký từ 13/11 đến 19/12/2026. Các mốc kỹ thuật ghi cách làm đã được kiểm hoặc ghi nhận trong mã. Chỉ áp dụng lời chỉ đạo trong đúng phạm vi và thời điểm nguồn ghi. Các thay đổi về vai xem M01. Số PR thuộc kho AI Together. Ngày ghi nhận có thể khác ngày triển khai. Cột nguồn phân biệt nơi ghi quyết định, phần thực hiện và hồ sơ sau merge. PR tài liệu không chứng minh tính năng đã chạy.

| Mã | Ngày | Quyết định hoặc thay đổi có căn cứ | Nguồn |
|---|---|---|---|
| Q01 | 13/11 | Chặn URL nguồn ngoài danh sách theo loại nguồn. Cấu hình nguồn và chứng cứ dùng thật là hai kiểm tra riêng. | OQ-25. PR #8 ghi quyết định, #9 thực hiện. |
| Q02 | 14/11 | Chỉ đối soát dữ liệu tổng hợp trong lát thử, không tự tạo dự án để xử lý nhóm mơ hồ. | OQ-26–27. PR #10 ghi quyết định và thực hiện. #11 ghi kết quả kiểm sau merge. |
| Q03 | 14/11 | Chỉ giữ trích đoạn ở kênh bật rõ ràng, xét lại khi sửa và che ngay lúc mất quyền. | OQ-28, OQ-30. PR #10 ghi quy tắc và thực hiện. #38 giao xác nhận phần còn mở của OQ-28. |
| Q04 | 14/11, cập nhật 26/12/2026 | Giữ hai loại phiếu. Ngưỡng cũ được thay bằng một người duyệt cho cả cấp tài khoản và đổi quyền. Người được cấp không tự duyệt. | OQ-29, M01. PR #10, #20 và #38 ghi lịch sử. |
| Q05 | 15/11 | Tách người nhận xét và người duyệt bản chuẩn, ghi căn cứ cấp và thu hồi. Giữ thẻ quyết định tài liệu trên web. | OQ-31–32. PR #12 ghi quyết định và thực hiện trên web. |
| Q06 | 15–16/11 | Điều phối dự án được trình phiếu cấp quyền duyệt bản chuẩn cho thành viên dự án mình. Người trình không biểu quyết cho đề xuất của mình. Riêng quyền nhận xét, mọi điều phối của dự án đều có thể thu hồi nếu ghi căn cứ. | OQ-33–35. PR #12 ghi quyết định và thực hiện OQ-34. PR #16 thực hiện Task 7c theo OQ-33 và OQ-35. #13 chỉ là hồ sơ sau merge của #12. |
| Q07 | 15–16/11 | Khi người chỉ định mất vai điều phối, quyền nhận xét vẫn có hiệu lực. Chỉ điều phối thấy cảnh báo này. Khi người nhận xét mất quyền đọc, hệ thống đánh dấu và tạm ngưng quyền nhận xét cho tới khi họ có quyền đọc trở lại. | OQ-39, OQ-40, OQ-43, DELIVERY-012. PR #12 thực hiện OQ-39 và OQ-40, ghi nhận cách hiển thị sẵn có ở OQ-43. |
| Q08 | 16/11 | Xếp phiếu còn bỏ phiếu được lên trước, mới tạo trước. Chairman quyết định xếp các phiếu đã đóng theo thời điểm đóng, mới nhất trước. Với phiếu đã hết hạn nhưng vẫn chờ và chưa có giờ đóng, nhóm triển khai chọn dùng giờ hết hạn để xếp thứ tự. Chỉ lấy 30 phiếu sau khi xếp. | OQ-47, DELIVERY-014. PR #14 ghi quyết định và sửa cách xếp. #15 ghi hồ sơ sau merge. |
| Q09 | 16–18/11 | Chỉ rút khi chưa ai đồng ý. Tự rút thì được trình lại ngay. Người trình xem được giai đoạn của phiếu. | OQ-48–52, DELIVERY-013. PR #16 ghi quyết định và thực hiện. #17 ghi nhận merge, #18 và #19 ghi kết quả kiểm lại và độ phủ. |
| Q10 | 18/11, cập nhật 26/12/2026 | S13 trước đây chỉ tính quyết định từ chối của Chairman. Nay cả đồng ý và từ chối của một người duyệt hợp lệ đều chốt phiếu đang chờ. | OQ-29, M01. PR #20 và #38 ghi lịch sử. |
| Q11 | 18/11 | Kiểm quyền đọc nháp và chặn xác nhận trên đầu vào cũ. Áp ranh giới dữ liệu trước khi lưu. | OQ-45–46. PR #21 ghi quyết định, #22 thực hiện. |
| Q12 | 18/11 | Kiểm cầu nối từ sự kiện Telegram thật, sửa mất người gửi và dấu gọi bot, theo dõi gửi biên nhận riêng. | DEPLOY-004, DELIVERY-020. PR #35 tích hợp bản sửa ngày 18/11 vào nhánh sản phẩm ngày 22/11. |
| Q13 | 19/11 | Đánh số bản sửa và thứ tự tin trong luồng. Kiểm phiên bản tin được trích và chặn xác nhận nháp khi thiếu mốc đối chiếu. Việc xử lý nháp khi đổi miền hoặc thiếu ánh xạ chờ thiết kế danh tính AI. Quy tắc lọc nội dung tin ở đầu vào chờ thiết kế luồng AI. | OQ-53–56, DELIVERY-016. PR #22 ghi lựa chọn. #24 thực hiện OQ-53. #25 ghi nhận merge, #26 ghi xác nhận bổ sung, #27 cập nhật hồ sơ. |
| Q14 | 19/11 | Chốt mốc nguồn của hồ sơ phát hành. Tin trả lời đến trước khi tin gốc ghi xong giữ luồng riêng như lúc nhận. | OQ-57–58. PR #24 ghi và thực hiện OQ-57. #26 ghi xác nhận hành vi sẵn có ở OQ-58. #27 cập nhật hồ sơ. |
| Q15 | 20–22/11 | Quy định kiểm trước 023, đo thời gian giữ khóa trên bản sao và phát hiện giao dịch bị hủy dù lệnh kết thúc. Xem phép đo còn mở ở §5. | DELIVERY-017–019. PR #28 kiểm phục hồi, #31 kiểm trước 023, #32 phát hiện giao dịch bị hủy. #30 và #33 ghi hồ sơ. #38 ghi phê duyệt đo. |
| Q17 | 22/11 | Tách cầu nối cổng web thành PR riêng, đưa thay đổi từ bản PM 0.8.0 vào nhánh sản phẩm để ra 0.9.0. | DELIVERY-020. PR #34 tách cổng web, #35 hợp nhất phần PM. #36 và #37 ghi hồ sơ đóng gói. |
| Q18 | 22–23/11 | Bảo toàn luồng bị giữ khi phục hồi. Việc xử lý thiếu số trước Z4 cần kiểm riêng theo quy trình đã chọn. | OQ-59, DELIVERY-021. PR #28 nêu câu hỏi, #38 ghi quyết định, #39 sửa phần bảo toàn luồng. #40 cập nhật hồ sơ. |
| Q19 | 25/11 | Mở tạo yêu cầu cho mọi thành viên Team Tech ở mọi dự án. Phân loại tin, duyệt yêu cầu và giao việc là các bước riêng. | Chỉ đạo Chairman trong GIAO-VIEC-5 bản 3 ngày 25/11 10:30, DELIVERY-022. PR #41 mở tạo yêu cầu, #42 nhận tin, #43 nhập lô. #44 ghi hồ sơ phát hành. |
| Q20 | 25–26/11 | Cowork theo ủy quyền mở rộng tập người nhận việc và cho phép duyệt theo lô. Phạm vi đọc ngoài dự án và cách điền lô còn chờ xác nhận tại Q-GV7-2/3. | Chairman 25/11 17:48, OQ-60–62, DELIVERY-023. PR #45 ghi quyết định và mở rộng giao việc, duyệt lô. #46 ghi hồ sơ phát hành. |
| Q21 | 26/11 | Phân biệt trả lời, tệp và gỡ nối nhầm. Giữ lý do cùng dấu vết liên kết cũ. | DELIVERY-024. PR #48 xử lý trả lời, #49 xử lý tệp và liên kết. #50 ghi hồ sơ phát hành. |
| Q22 | 26/11 | Giới hạn nhắc theo dự án và thời hạn tin. Tách quy tắc lịch nhóm khỏi việc bật đích thực tế. | DELIVERY-025. PR #51 thực hiện nhắc theo ngữ cảnh. #52 ghi hồ sơ phát hành. |
| Q23 | 27/11 | Cố định đường tìm đối tượng SQL, hiện lỗi gốc của migration và giữ mã chính khi tách dòng nhập. | DELIVERY-026–027. PR #53 sửa SQL, #55 sửa báo lỗi migration, #57 sửa nhập lô. #54 và #58 ghi hồ sơ phát hành. |
| Q25 | 28/11–03/12 | Kiểm cây plugin theo thứ tự nạp và quyền thực của dịch vụ. Không xác định được danh tính hay thư mục quét thì dừng. | OQ-63–65. PR #59 đặt quy tắc và kiểm trước cài. #60, #61, #62 và #63 bổ sung kiểm tra. #61 cũng cập nhật OQ-63. |
| Q26 | 03–07/12 | Chuyển lỗi nhận sai trạng thái bộ hẹn giờ từ V2 sang đầu V3, buộc sửa trước đóng gói. Tách thẻ trạng thái khỏi bộ sinh số đo. | Bình luận #64, OQ-66–68. PR #64 làm thẻ V2. Bình luận trên PR giao sửa lỗi đầu V3. #65 bổ sung nguồn số đo và sửa lỗi. |
| Q27 | 06/12 | Đưa yêu cầu Tech qua bot libetech, giữ phạm vi hệ theo tài liệu kiến trúc LIQ. | QĐ-20261206-02, QĐ-20261206-06 |
| Q28 | 09/12 | Kiểm hai gateway riêng trước và sau nâng cấp, khi quay lui và trên trang trạng thái. Không cộng bù thiếu giữa hai gateway. | RUNBOOK-098 §6 và §8. PR #70 bổ sung kiểm hai gateway trong mã và quy trình. #68 đóng gói, #69 sửa hướng dẫn trước thay đổi này. |
| Q29 | 10/12 | Mỗi việc chỉ cập nhật một nơi theo bên giao và nghiệm thu. Dẫn chiếu giữa hai sổ khi cần. | QĐ-20261210-01 |
| Q30 | 10–12/12 | Tách mã nguồn khỏi mã băm bản dựng, kiểm health và phục hồi đúng cấu hình khi quay lui. | RUNBOOK-098 §4 và §9. PR #71 ghi kinh nghiệm triển khai, #72 và #73 sửa kiểm mã băm và quay lui, #74 và #75 chỉnh quy trình. #77 chốt nguồn mã băm, SOURCE_SHA và phạm vi quay lui. |
| Q31 | 11–12/12 | Proxy dừng sạch khi nhận SIGTERM. Cổng 4.6b buộc biên nhận mới, cùng lượt và đúng tuyến. | Bình luận #76, RUNBOOK-098 §4.6b và §8.2. PR #76 sửa proxy và cổng kiểm. #77 bổ sung hướng dẫn quay lui. |
| Q33 | 17–18/12 | Theo dõi riêng nhánh thử, phần đã gộp và phương án thay thế. Tránh tích hợp trùng phần sửa đã có ở Q35. | OQ-72. PR #78 và #79 đóng không gộp. #80 và #81 đã gộp. #82 chưa gộp. #83 thay đổi phương án. |
| Q35 | 18/12 | Dùng bản V4 với đích được phê chuẩn, bỏ age. Giữ bản cục bộ và chỉ bật ngoài máy sau khi kiểm đủ điều kiện. | Chairman 18/12 14:11, OQ-72. PR #83 ghi quyết định và sửa quy trình sao lưu ngoài máy OQ-72. Hai script và bốn unit systemd của V4 cục bộ giữ nguyên. Việc bật sao lưu ngoài máy cần phê duyệt riêng. |

<a id="cau-mo"></a>
## 5. Câu mở và bất nhất

### Phần chưa khép trong OPEN-QUESTIONS

OQ-01–21 đã có hướng ngày 12/11, một số điều kiện còn mở. OQ-22–24 đã chọn cách chạy bộ chiếu, giới hạn tuyên bố về kiểm thực tế và chống dùng lại mã thao tác tài liệu khác dự án.

| Nhóm | Điều cần xác nhận hoặc hoàn tất | Căn cứ |
|---|---|---|
| OQ-07 · TL-01, TL-05 | Trước khi thí điểm, chốt quyền truy cập nguồn và chính sách lưu giữ, thử khôi phục kho bản chuẩn thành công ít nhất một lần. Khi chưa đủ, chỉ quản lý chỉ mục, tham chiếu và nháp. Chưa được đóng băng, tải lên, duyệt hoặc công bố bản chuẩn thật. Phục hồi CSDL V4 chưa chứng minh kho tài liệu đạt yêu cầu. | OQ-07, ADR-002 |
| OQ-09 | Chứng minh cùng một tin nhóm đến cả cầu nối AI OS và plugin priority1 trên đường nhận thật. Đối soát thủ công inbox với sổ ticket thật qua hai bản kê do mỗi bên tự xuất. Giữ nguyên priority1 và dừng chờ Chairman khi chưa đủ bằng chứng. | OQ-09, OQ-26 |
| OQ-14 · TL-04 | Trước khi bật Z4, mã phải qua các bước kiểm, có thiết kế và migration riêng cho danh tính chạy AI. Chairman phải duyệt bảng phân loại dữ liệu được phép đưa vào từng mô hình và cho phép bật Z4 bằng quyết định riêng. Khi còn thiếu, chỉ thử với đầu ra giả lập, chưa gọi mô hình. | OQ-14, ADR-002, DELIVERY-012 |
| GV-11 · OQ-18, OQ-19 | Đề 28/11 dành V3 cho sổ phát hành, sao lưu, sự cố và thay đổi, V4 cho quản trị qua giao diện. Gói 0.9.8 dùng V3 cho nguồn số đo và V4 cho sao lưu, phục hồi thử. Chưa đủ bằng chứng nghiệm thu các sổ và màn hình theo đề ban đầu. Xem [phạm vi còn lại](IMPLEMENTATION-ROADMAP.md#gv-11). | GV-11, DELIVERY-028, OQ-18 và OQ-19 |
| OQ-29 · Q04 | Ngày 26/12/2026 chốt một người duyệt, cấm tự cấp, đóng phiếu ngay khi từ chối. Giữ hạn phiếu hiện hành. Kiểm riêng UAT sau khi được phép. | OQ-29, DELIVERY-011, Q10, PR #38 |
| N2 và khóa 023 | N2 cần biên nhận trên gateway thật cho biết tin gặp lỗi khóa được thử lại hay bị mất. Cần mốc lấy và thả khóa của 023 để kiểm ngưỡng giữ khóa dưới 500 ms. Số đo 520 ms là thời gian toàn lệnh. Việc đánh số đủ hai bản tin cũ chưa chứng minh thời gian giữ khóa. | DELIVERY-018, biên nhận 0.9.0 và 0.9.1 |
| Lát 2–3 | Rà các diễn giải về quyền, xử lý trùng, tài liệu và giao diện theo phân công ngày 22/11. Chưa rõ phạm vi từng đầu mối và kết quả xác nhận từng mục. | OQ-28, OQ-29, PR #38 |
| OQ-45–46, 53–58 | Trước khi mở Z4, kiểm chính sách lưu, che, miền thiếu hoặc đổi, nguồn thiếu mã, bản sửa và nháp cũ bằng đúng vai. Chưa thấy biên nhận cho phép ghi thật. | OQ-45–46, OQ-53–58 |
| N6 và N15 | Trước Z4, mã xử lý phải tự lấy các bản sửa từ ngữ cảnh và ghi đè giá trị do mô hình khai. Chốt quy trình sửa thiếu số và khóa khi bảo trì. | Điều kiện trước Z4, OQ-59 |
| OQ-59 | Tách cách xử lý luồng bị giữ trước và sau khi mở Z4. Kiểm đường phục hồi bảo toàn luồng bị giữ và quy trình đánh số lại có thẩm quyền. | DELIVERY-021 |
| OQ-60–62, Q-GV7-1…6 | Tách đề xuất ban đầu và điều chuyển. Phạm vi đọc ngoài dự án (Q-GV7-2) và cách điền ô trống khi duyệt lô (Q-GV7-3) là hành vi đang chờ xác nhận. Rà cả Q-GV7-1 và 4–6. | OQ-60–62, DELIVERY-023 |
| Q-GV5D-1…2, Q-GV5E-1…2 | Tin bị từ chối có trả lời không, che ghi chú ra sao, ai được gỡ và khi nào được nối lại cùng cặp? B6 mới chứng minh một lần gỡ. | Q21, biên nhận B6 ngày 28/11 |
| Q-GV5F-1…7 | Xác nhận quyền bộ chiếu, đổi giờ hay đổi ngày, nghỉ lễ, cách tính GO LIVE, tuổi tin, nhóm chung và danh sách theo dự án. | DELIVERY-025, Q22 |
| OQ-63, 65 | Đã có kiểm trước cài. Lần cài tiếp theo phải đối chiếu đường quét, thứ tự thắng, người chạy và loại dịch vụ với môi trường thực. | PR #59–63 |
| OQ-64 | Chốt nguồn, lược đồ và vị trí siêu dữ liệu bản phát hành. Runbook cũ nay đã có trong repo. | DELIVERY-028 |
| OQ-66 | Ai được xem trang và API trạng thái sau khi thay đổi vai? | OQ-66, M01 |
| OQ-67–68 | Hai gateway và bản nạp đã đo được. Cần kiểm biên nhận còn khớp tiến trình sau lượt chạy theo lịch, kể cả khi bản trên đĩa đổi. | Biên nhận ngày 19/12, M04 |
| OQ-69 | Quy trình nào phục hồi bản trước 033 với gói mới và kiểm lại trigger? | DELIVERY-028 |
| OQ-70 | Ràng buộc tổ chức và quyền tối thiểu của tài khoản quan sát được kiểm đến đâu ở CSDL? | DELIVERY-028 |
| OQ-71 | Xác nhận định dạng thời điểm khởi động, chế độ chạy plugin và thứ tự nâng web khi môi trường đổi. | DELIVERY-028 |
| OQ-72 | Chưa bật. VH-06 đã xong ở #90. Giữ tạm dừng tới khi duyệt bật riêng. Chỉ đóng sau hai lượt kéo tự động liên tiếp đúng hạn trên hai bản sao khác nhau, từng lượt có ACK khớp SHA-256. Cần một lần diễn tập PostgreSQL 16 có ACK khớp SHA-256, khớp 81 bảng, còn 0 CSDL tạm. Kiểm cả trạng thái xanh và đỏ trên trang vận hành. Codex đối chiếu, Cowork kiểm độc lập, Chairman chốt. | OQ-72, tiêu chí diễn tập, VH-06 |

### Những chỗ các nguồn chưa khớp

| Mã | Hai ghi nhận | Cần gì để kết luận |
|---|---|---|
| M01 | Ngày 26/12/2026 chốt bốn thao tác ở HT-04. Phân biệt ghế duyệt tài khoản, BoM Tech và ghế dự án. | Không suy rộng sang quyền xem vận hành, nghiệm thu đầu ra hay ký kỹ thuật. Kiểm triển khai và UAT riêng. |
| M02 | PR đồng bộ đợt 1 lấy `7cefa986` trên `libetech-ai-os` làm gốc, đưa P2 `7ce317c8` và bản vá P3 vào hai commit riêng. Chỉ đóng M02 khi PR được gộp. | Đối chiếu cây phát hành và phần cấu hình riêng, thứ tự migration 001–034 và cầu nối 0.3.8 trước khi dựng lại. |
| M03 | Quy trình có mô tả tiếp nhận nhóm chung. Quyết định ngày 28/11 giữ tính năng này tắt. | Chốt EV-12, kiểm lại EV-13 và quyết định kênh trước khi đổi cấu hình. |
| M04 | Lịch nhóm 031 tắt ở mốc 14/12. Lịch PM nhắc riêng 08:30 bật ngày 18/12 theo biên bản P2. | Đã đối chiếu. Lượt 08:30 ngày 21/12 có 5/5 biên nhận `delivered` tới 3 người trước 08:45. Kết quả xác nhận kênh đã nhận tin. Chưa xác nhận người đọc. |
<a id="nguon"></a>
## 6. Nguồn và cách duy trì

**Mốc quét 19/12/2026.** Đối chiếu 44 nhánh, 601 commit phân biệt, 580 commit trong lịch sử nhánh sản phẩm, 83 PR và 47 bình luận. Đối chiếu thêm hồ sơ Claude Code, Antigravity, Codex, các bản bot và quyết định của Chairman. Chi tiết kiểm từng nguồn lưu nội bộ.

**Phân bổ theo hồ sơ.** Có 390/601 commit mang dấu đồng tác giả Claude. Sau khi loại lịch sử chung với lab và commit gộp, 431 commit gồm Claude Code 367 (85,2%), Antigravity 43 (10,0%), Codex 15 (3,5%) và chuyển nhánh PM 6 (1,4%). Tỷ lệ làm tròn riêng. Đây là cách quy nguồn theo commit và gói PR. Không dùng để tính KPI.

### Tra từ mã đến bên thực hiện và PR

Bảng ghi phần việc có căn cứ. PR về thiết kế, mã hoặc đóng gói chưa đủ chứng minh đã triển khai. Dấu “chưa rõ” giữ chỗ cho bằng chứng còn thiếu.

| Mã liên quan | Bên thực hiện | PR và phạm vi xác minh |
|---|---|---|
| **HT-01, HT-02, HT-03** | Codex đối chiếu hồ sơ. Claude Code sửa phản hồi | Kiểm tài khoản và Telegram qua hồ sơ tháng 11. Chưa rõ PR khởi tạo. PR #2 sửa phản hồi HT-03. |
| **Q04** | Claude Code | PR #10 tách phiếu đổi quyền và cách đếm phiếu. PR #20 ghi xác nhận S13 (Q10). PR #38 ghi phân công ngày 22/11. |
| **HT-04, Q06, Q07, Q08, Q09, Q10** | Claude Code | Q06 do PR #12 ghi và thực hiện phần thu hồi. #16 thực hiện Task 7c. Q07 thuộc #12, Q08 thuộc #14, Q09 thuộc #16. #20 ghi Q10. #38 giao xác nhận phần còn mở. Thẩm quyền mới chờ M01. |
| **HT-05, TL-01, TL-05, Q01, Q11** | Claude Code | PR #6 về sổ. Q01 do #8 ghi và #9 thực hiện. Q11 do #21 ghi và #22 thực hiện. Chưa đủ bằng chứng công bố TL-05. |
| **TL-02, TL-03, TL-04, Q05, Q13, Q14** | Claude Code | PR #12 làm sáu kỹ năng và Q05. #22 ghi lựa chọn cho Q13. #24 thực hiện OQ-53 và OQ-57. #26 ghi xác nhận OQ-58 của Q14. Xem phạm vi còn mở ở §4. |
| **BT-01, BT-02, BT-03, Q02, Q03** | Claude Code | PR #10 thực hiện Q02 và Q03. #11 ghi kết quả kiểm. #38 giao xác nhận OQ-28. #42 mở đường tiếp nhận. Đối chiếu tuyến theo DEPLOY-004. Việc bật kênh cần quyết định riêng. |
| **BT-01, Q12, Q17** | Codex chuyển phần PM, Claude Code hợp nhất | PR #34 tách cổng web. #35 tích hợp Q12 và phần PM của Q17. #36 và #37 ghi hồ sơ gói. Sáu commit tính riêng theo DELIVERY-020. |
| **BT-04, BT-06, Q21** | Claude Code | PR #48 và #49 thực hiện Q21. #50 ghi hồ sơ. Codex đối chiếu ca B6. |
| **BT-05, Q22** | Claude Code | PR #51 thực hiện Q22. #52 ghi hồ sơ. Lịch 031 tách khỏi lịch nhắc riêng tháng 12. |
| **CV-01, CV-02, Q19, Q20** | Claude Code | PR #41, #42 và #43 thực hiện Q19. #45 thực hiện Q20. #44 và #46 ghi hồ sơ. Xem phạm vi còn chờ xác nhận ở §4. |
| **CV-03, Q23** | Claude Code đóng gói, Codex đối chiếu bản vá | PR #53 sửa SQL, #55 sửa báo lỗi migration, #57 sửa nhập và tách mã. #54 và #58 ghi hồ sơ. |
| **CV-04, CV-05, CV-06, Q29** | Codex triển khai và đối chiếu | Hồ sơ PM tháng 12. Đồng bộ P2 theo M02 trong PR đợt 1. |
| **CV-07, CV-08, CV-09, CV-10** | Chairman quyết phạm vi, chưa rõ bên triển khai trọn gói | SPEC-003, SPEC-008, SPEC-009. Chưa rõ PR nghiệm thu đầy đủ. |
| **Q15, Q18** | Claude Code | PR #28, #31 và #32 thực hiện kiểm phục hồi và 023. #38 ghi phê duyệt đo và quyết định Q18. #39 bảo toàn luồng khi phục hồi. |
| **VH-01, Q25** | Antigravity | PR #59–63 về kiểm trước cài. |
| **VH-02, Q26, Q28** | Antigravity | PR #64 làm thẻ, #65 bổ sung nguồn số đo và sửa lỗi Q26. #70 kiểm từng gateway theo Q28. Xem phạm vi GV-11 ở §5. |
| **VH-03, Q30, Q31** | Antigravity và Codex | Antigravity chỉnh hướng dẫn ở PR #71–75 và sửa proxy, cổng kiểm ở #76. Codex chỉnh hướng dẫn về mã bản dựng và quay lui ở #77. |
| **VH-04** | Antigravity viết, Codex đối chiếu | PR #66–67, phục hồi tại chỗ theo biên bản 13/12. |
| **VH-05, VH-07, Q33, Q35** | Codex | PR #80 và #81 đã gộp, #83 thay đổi phương án. Xem Q33 về các nhánh chưa gộp. Việc bật cần phê duyệt riêng. |
| **VH-06** | Codex nhận đề, Cowork kiểm | Quyết định 18/12 16:44. PR #90 đã gộp. |
| **Q27** | Chairman quyết, Cowork giữ sổ | QĐ-20261206-06 về đường nhận yêu cầu. Quyết định nghiệp vụ không cấp quyền triển khai. |

**Giới hạn.** Bản quét bot dùng nội dung làm việc của ba kho. Hai trong ba mẫu có tệp khác commit tham chiếu, đã đối chiếu theo mã băm từng tệp. Chưa có nguồn ký quy chế, biên nhận bật Z4, bằng chứng nạp cổng web mới nhất hoặc PR đồng bộ P2.

**Khi có thay đổi**, giữ mã yêu cầu, ghi dòng quyết định kèm ngày và nguồn, liên kết PR và bản phát hành. Cập nhật trạng thái sau khi có đúng loại bằng chứng. Đánh dấu “chưa rõ nguồn” nếu thiếu căn cứ. Cowork đối chiếu lại câu mở và lộ trình, trình Chairman phần cần quyết định.
