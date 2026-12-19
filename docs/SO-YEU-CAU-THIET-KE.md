# Sổ yêu cầu và thiết kế AI Together

**AI Together là hệ vận hành, quản lý và sản xuất của LibeTech.** [Runbook 0.9.8](RUNBOOK-098-20261207.md#L3-L5) xác nhận web đã nghiệm thu. Bước tiếp theo của OQ-72 là kiểm chứng cứ diễn tập trước khi bật sao lưu ngoài máy.

Version **0.1** · 19/12/2026 · giờ Việt Nam · mốc mã nguồn `103955ec` trên `libetech-ai-os`.

**Giữ sổ** — Cowork. **Quyết định** — Chairman. **Biên soạn** — Codex. Bản dành cho kho mã công khai. Biên bản sau phát hành, danh mục phiên và căn cứ phân công chi tiết được lưu riêng.

[Phạm vi](#pham-vi) · [Yêu cầu](#yeu-cau) · [Bot](#bot) · [Quyết định](#quyet-dinh) · [Câu mở](#cau-mo) · [Nguồn](#nguon) · [Lộ trình](IMPLEMENTATION-ROADMAP.md)

<a id="pham-vi"></a>
## 1. Ba phần cùng một hệ

| Phần | Trách nhiệm | Nơi kiểm |
|---|---|---|
| LibeTech AI OS | Web, tài khoản, phiên, phân quyền, dịch vụ nghiệp vụ, PostgreSQL và quan sát vận hành | Nhánh `libetech-ai-os`, [kiến trúc ứng dụng](ARCHITECTURE.md), [ADR-002](ADR-002-project-document-ownership.md) |
| Bot `libetech` | Tiếp nhận theo kênh, tra cứu có quyền, chuyển biên nhận và nhắc việc | [Cầu nối](../bot-plugin/), [cổng web](../dashboard-plugin/), [kỹ năng](../skills/) |
| Bảng việc AI Together | Theo dõi việc nội bộ Tech từ yêu cầu đến bằng chứng, tiến độ và nghiệm thu. Mỗi việc có một nơi cập nhật | [SPEC-008](SPEC-008-PM-operating-loop-20261111.md), QĐ-20261210-01 |

Nhánh `main` giữ ứng dụng AiTogether gốc ở lab, ngoài phạm vi phát triển của sổ. Quan hệ với **LBROS, Hermes và BTNET Core** tra tại tệp kiến trúc `LibeAIOS_KienTruc.md` của vault LIQ, §8a. Chỉ dẫn chiếu tài liệu kiến trúc đó. Hai quyết định về nơi nhận việc và nơi cập nhật được áp dụng ở §3.

**Thẩm quyền.** Bản thiết kế này bỏ vai BoM Tech khỏi các bước duyệt. [Dự thảo quy chế](QUY-CHE-DU-THAO-BOM-TECH.md#L1-L5) chưa ký. Sổ không chỉ định người thay thế. Duyệt quyền, xác nhận tiến độ, chấp nhận kỹ thuật và nghiệm thu nghiệp vụ là các hành động riêng. Xem M01 về khác biệt với mã hiện có.

<a id="yeu-cau"></a>
## 2. Yêu cầu hiện hành

**Cách đọc.** Trạng thái ở đây phản ánh mức chứng minh bằng nguồn công khai. Khi cần điều hành, dùng bản đối soát nội bộ mới nhất. “đã chạy” chỉ xác nhận thao tác và thời điểm nêu trong nguồn. “đã có mã chưa bật” cần bước kích hoạt riêng. “đang làm” gồm phần còn thiếu nghiệm thu. “chờ quyết” cần xác nhận thẩm quyền hoặc phạm vi. “bỏ” giữ lại để tránh áp dụng lại quyết định cũ. Bản trong cột cuối là bản mã, bản chạy hoặc mốc thiết kế để truy vết.

Các tên `SPEC-nnn`, `DELIVERY-nnn`, `RUNBOOK-nnn` chỉ tệp cùng tiền tố trong `docs/`. `OQ:L…` là dòng của [OPEN-QUESTIONS.md](OPEN-QUESTIONS.md) tại mốc mã ở đầu sổ. Mã QĐ chỉ là tham chiếu. Danh mục bằng chứng có thể tra trong kho ở §6.

| Mã | Yêu cầu | Nguồn | Trạng thái | Bản / mốc |
|---|---|---|---|---|
| HT-01 | Tách tài khoản tổ chức, phiên đăng nhập, phạm vi dự án và quyền dịch vụ trên PostgreSQL. | SPEC-002:18–25, DELIVERY-005:1–17 | đã chạy | 0.2.0 → 0.5.0 |
| HT-02 | Ghép Telegram qua tin riêng, kiểm đúng SHA và từ chối ở nhóm ngoài phạm vi. | TELEGRAM-GROUP-VERIFICATION-20261109T0922.json:1 | đã chạy | 0.2.0, ca thử 09/11 |
| HT-03 | Cho thành viên đề nghị đăng ký, báo lỗi hoặc sáng kiến và theo dõi xử lý theo dự án. | SPEC-006:1–22, DELIVERY-005:1–17 | đã chạy | 0.5.0 |
| HT-04 | Xác định lại người có quyền cấp tài khoản, đổi quyền, duyệt và điều chuyển việc sau thay đổi về vai. | QUY-CHE-DU-THAO-BOM-TECH.md:1–5, M01 | chờ quyết | sau 0.9.8 |
| HT-05 | Tách quyền theo miền báo cáo, dự án, tài khoản và kênh. Thiếu căn cứ thì đóng quyền đọc. | ADR-002:1–40, OQ:L855–865, L944–973 | đang làm | P1.0–P1.2 |
| TL-01 | Mỗi dự án có sổ tài liệu, chủ sở hữu, nguồn chính, bản sửa và mẫu T0–T6. | SPEC-009:1–46, DELIVERY-010:5–9 | đang làm | P1.0, 013–015 |
| TL-02 | Kiểm đúng bản sửa, tách người trình và người có quyền quyết định, truy lại lịch sử. | DELIVERY-012:5–9, OQ:L364–465 | đang làm | P1.2, 019–021 |
| TL-03 | Theo dõi phụ thuộc và đánh dấu nháp cũ khi nguồn đổi, kiểm lại quyền lúc mở. | OQ:L855–865, L944–973, DELIVERY-015:1–15 | đang làm | 0.9.0 |
| TL-04 | Cho sáu kỹ năng soạn đề xuất có nguồn trong Z4, không tự ghi kết quả nghiệp vụ. | SPEC-009:93–104, DELIVERY-012:7–9 | đã có mã chưa bật | P1.2 |
| TL-05 | Chia sẻ bản được phép xem và tra ngược về nguồn, đúng phiên bản và người nhận. | SPEC-009:50–92, lộ trình gốc:13–18 | đang làm | P1.3 |
| BT-01 | Ghi tin hợp lệ thành ứng viên, chống lặp, trả mã IN và theo dõi biên nhận. | DEPLOY-004:17–25 | đã chạy | 0.8.0 |
| BT-02 | Chỉ tiếp nhận từ kênh được phép, từ chối khi ánh xạ dự án mơ hồ. | OQ:L297–310, BOT-GROUPS-20261126.md:7–15 | đã chạy | 0.8.0, ca pilot |
| BT-03 | Giữ tiếp nhận nhóm chung tắt tới khi xác minh cách lưu nội dung và quyền nhận tin. | RUNBOOK-GV5-B-POOL.md:1–13 | đã có mã chưa bật | 0.9.1 trở đi |
| BT-04 | Gỡ riêng liên kết tin–việc sai, để lại lý do và giữ các liên kết khác. | DELIVERY-024:5–20, OQ:L1299–1304 | đang làm | B6, 0.9.3 |
| BT-05 | Nhắc theo ngữ cảnh nhóm đủ quyền, loại bản tin cũ và giữ lịch thay đổi có căn cứ. | DELIVERY-025:5–20, OQ:L1309–1334, RUNBOOK-098:4399 | đã có mã chưa bật | 0.9.4, 031 |
| BT-06 | Phản hồi theo đúng luồng, xử lý tệp và che phần ghi chú bị giới hạn khi tra cứu. | DELIVERY-024:5–20, OQ:L1291–1304 | đang làm | 0.9.3 |
| CV-01 | Cho thành viên Tech lập yêu cầu ở mọi dự án và chọn người thực hiện thuộc danh sách hợp lệ. | DELIVERY-023:7–21 | đang làm | 0.9.2 |
| CV-02 | Xem trước, xác nhận nhập theo lô và chống tạo trùng, giữ nguyên bảng nguồn. | OQ:L1220–1241, DELIVERY-023:7–24 | đang làm | 0.9.2 → 0.9.7 |
| CV-03 | Phân biệt mã việc chính với mã tham chiếu khi tách dòng và khi nhập lại. | DELIVERY-027:1–24 | đang làm | 0.9.7 |
| CV-04 | Ghi tiến độ ở một nơi, tách bàn giao, xác nhận kỹ thuật và nghiệm thu nghiệp vụ. | QĐ-20261210-01, SPEC-003:1–30 | đang làm | 2A |
| CV-05 | Phát hiện đầu việc trễ hoặc thiếu hạn theo dự án. | SPEC-008:1–32, DELIVERY-025:5–20 | đang làm | PM |
| CV-06 | Kiểm điều kiện nhắc và theo dõi kết quả giao. | OQ:L1309–1334, BOT-GROUPS-20261126.md:28–37 | đang làm | PM |
| CV-07 | Truy cùng bằng chứng từ dashboard dự án và nhân sự, giải thích công thức từng kỳ. | SPEC-003:1–30, lộ trình gốc:110–111 | đang làm | 2B |
| CV-08 | Chốt công thức, phạm vi xem và mục đích trước khi dùng điểm cho KPI hoặc lương. | SPEC-003:1–30, lộ trình gốc:132–141 | chờ quyết | 2B |
| CV-09 | Xác định phạm vi quản lý sự cố, năng lực đội, chi phí, dịch vụ và bảo trì. | SPEC-008:1–32, lộ trình gốc:17–18 | chờ quyết | PM mở rộng |
| CV-10 | Liên kết Dev Factory theo hợp đồng, trả bằng chứng build, kiểm thử, phát hành và cập nhật tài liệu. | SPEC-009:1–20, lộ trình gốc:113–114 | chờ quyết | giai đoạn 4 |
| VH-01 | Kiểm danh tính chạy, quyền đọc, bản plugin thắng khi trùng và chỗ đặt bản sao trước khi cài. | RUNBOOK-PREFLIGHT.md:1–26, OQ:L1335–1353 | đã chạy | 0.9.8 V1 |
| VH-02 | Quan sát từng gateway, bản cầu nối đang nạp và outbox, chỉ tính đạt khi đúng từng phần. | RUNBOOK-098:3–5, L4394–4400 | đã chạy | 0.9.8 V2–V3 |
| VH-03 | Kiểm đúng bản web qua health, chặn bridge trên đường công khai, giữ bằng chứng khi quay lui. | RUNBOOK-098:3–5, PR #76–77 | đã chạy | 0.9.8, §4.6b |
| VH-04 | Giữ bảy bản cục bộ, tự thử phục hồi, đối chiếu hàm băm, số bảng và cơ sở dữ liệu tạm. | OQ:L1396–1400, RUNBOOK-BACKUP.md:1–25 | đang làm | 0.9.8 V4 |
| VH-05 | Kéo bản V4 ngoài máy qua kênh giới hạn và xác nhận bằng biên nhận khớp SHA. | OQ:L1396–1400, PR #83 | đã có mã chưa bật | OQ-72 |
| VH-06 | Thử trạng thái đỏ và xanh của biên nhận diễn tập trong PR riêng trước khi bật. | OQ:L1396–1400, PR #83 | đang làm | sau #83 |
| VH-07 | Loại quy trình mã hóa age và giữ khóa giải mã của phương án cũ. | Chairman 18/12 14:11, OQ:L1397, PR #83 | bỏ | thay #80–81 |

<a id="bot"></a>
## 3. Bot libetech

**Đầu vào.** Yêu cầu Tech qua bot `libetech` theo QĐ-20261206-06. Việc nội bộ Tech cập nhật tại bảng AI Together. Việc do BU giao và nghiệm thu cập nhật trên thẻ LBROS theo QĐ-20261210-01. Khi có cả hai hồ sơ, lưu dẫn chiếu. Nếu chưa biết thẻ tương ứng, đánh dấu thiếu mã để đối soát, tránh tạo bản thứ hai.

**Phiên bản theo nguồn công khai.** Hồ sơ `libetech` sử dụng `libetech-ai-os-bridge`. Gói web 0.9.8 nghiệm thu 09/12 có mốc 0.3.7 ở [§8](RUNBOOK-098-20261207.md#L4394-L4400). [Plugin cổng web](../dashboard-plugin/plugin.yaml) khai phiên bản riêng 0.1.0. Với lần triển khai sau, kiểm biên nhận đang nạp trong sổ vận hành nội bộ. Không dùng hai manifest làm bằng chứng bản hiện hành.

### Từ tin đến kết quả

1. Kiểm kênh, người gửi, quyền và dự án. Ghi ứng viên một lần theo định danh sự kiện. Mã **IN** chứng minh đã ghi nhận. Outbox theo dõi riêng kết quả giao biên nhận.
2. Người được phép phân loại, xác nhận và chọn hệ thống đích. Nối với việc có sẵn hoặc lập yêu cầu việc **WR**. Truy được nguồn, phiên bản, người thao tác và lý do gỡ liên kết.
3. Kiểm quyết định hợp lệ rồi tra **việc đã tạo** và người được giao. Chỉ có IN, tin trả lời hoặc WR chưa đủ chứng minh đã tạo việc. Thiếu thẩm quyền rõ ràng thì giữ trạng thái chờ ở sổ.
4. Chủ việc cập nhật tiến độ tại nguồn. Đối chiếu phiên bản bàn giao, bằng chứng kỹ thuật và kết quả nghiệm thu nghiệp vụ riêng. Không suy ra nghiệm thu từ trạng thái đóng ticket.
5. Đến lịch, đối chiếu việc thuộc diện nhắc với người nhận và kết quả từng lần gửi. Phân biệt được miễn nhắc, bị giữ, đang chờ, lỗi và `delivered`. Trạng thái cuối này chỉ chứng minh kênh đã nhận tin, chưa xác nhận người đã đọc.

Nguồn — [nhóm và quyền](BOT-GROUPS-20261126.md), [GV5 D–E](DELIVERY-024-gv5-d-e-release-093-20261126.md), [đối soát và nghiệm thu](SPEC-003-team-access-evidence-dashboards.md). Các điều kiện vai trong tài liệu cũ cần đối chiếu M01.

| Kênh | Phạm vi mô tả trong BOT-GROUPS | Giới hạn |
|---|---|---|
| LibeAI | Ghi ứng viên ở dự án duy nhất đã cấu hình, trả mã IN cho tin gọi bot, tra theo quyền | Thiếu ánh xạ hoặc nhiều dự án thì dừng. Không suy mọi tin thường đều được chuyển đến bot |
| Dragon Forge | Chỉ xem xét `poolChats` theo runbook riêng | Chỉ xem xét sau EV-12 và EV-13. Không thu nội dung nhóm hoặc tự ánh xạ dự án |
| Libe – Xeca và nhóm chưa cấp | Từ chối đọc và tiếp nhận ở cấu hình pilot | Không suy quyền từ tên nhóm hoặc danh tính ở nhóm khác |
| Tin riêng | Ghép tài khoản, tra đúng SHA trong dự án có quyền, xem trả lời cá nhân và nhận nhắc đủ điều kiện | Lệnh xử lý phiếu trong mã cũ cần kiểm thẩm quyền M01. Không dùng tin riêng để mở quyền cho nhóm |

### Quyền và kỹ năng

| Thành phần | Đọc | Ghi có giới hạn |
|---|---|---|
| Cổng web và tra cứu | Phiên hợp lệ, quyền người đã ghép giao với phạm vi chat. Kiểm chính xác SHA | Ghép danh tính qua mã ngắn hạn. Tra cứu không sửa việc |
| Tiếp nhận | Sự kiện do gateway cung cấp, danh sách kênh được phép và chính sách trích đoạn | Ghi vào inbox qua danh tính máy tiếp nhận riêng, giữ nguồn và xử lý lặp |
| Chuyển tin | Outbox và đích hợp lệ qua danh tính máy gửi riêng | Ghi biên nhận, lỗi hoặc chờ thử lại. Không tự quyết định hay nghiệm thu |
| Trợ lý PM/BA | Chỉ lấy ngữ cảnh và bản sửa được phép | Đích thiết kế là nháp Z4. Còn thiếu bằng chứng bật mô hình và quyền ghi. Không tự xuất bản |

Ba danh tính máy cho tra cứu, tiếp nhận và chuyển tin tách quyền. Không lấy người dùng hoặc tổ chức do mô hình tự khai. Nguồn — [ADR-002](ADR-002-project-document-ownership.md), [quy tắc repo](../AGENTS.md), [đăng ký lệnh và hook](../bot-plugin/__init__.py#L1973-L1988), [manifest cầu nối](../bot-plugin/plugin.yaml). Mã trên nhánh còn đăng ký lệnh ghép, tra cứu, xem phiếu và chọn Yes/No. Danh sách lệnh trong mã không chứng minh quyền thực thi hiện tại.

Sáu kỹ năng có [manifest](../skills/) và hợp đồng theo [SPEC-009](SPEC-009-PM-BA-DOCUMENTS-20261111.md#L93-L104). `intake-analyst` tách yêu cầu, `ba-elicitation` tìm điểm phải hỏi, `pm-planning` đề xuất kế hoạch, `technical-writer` soạn tài liệu, `doc-reviewer` rà đúng bản sửa, `release-librarian` đối chiếu hồ sơ phát hành. [DELIVERY-012](DELIVERY-012-review-skills-20261115.md#L5-L9) ghi kiểm thử với đầu vào mẫu.

<a id="quyet-dinh"></a>
## 4. Quyết định và thay đổi sau SPEC/ADR

Nhật ký từ 13/11 đến 19/12/2026. Mã quyết định giữ nguyên giữa các bản. Chỉ liệt kê những dòng có thể công bố. Các mốc kỹ thuật ghi cách làm đã được kiểm hoặc ghi nhận trong mã. Chỉ áp dụng lời chỉ đạo trong đúng phạm vi và thời điểm nguồn ghi. Các thay đổi về vai xem M01. Số PR thuộc [kho AI Together](https://github.com/liberico-ai/ai-together/pulls). Dòng ngày theo hồ sơ, không mặc định là ngày triển khai.

| Mã | Ngày | Quyết định hoặc thay đổi có căn cứ | Nguồn |
|---|---|---|---|
| Q01 | 13/11 | Chặn URL nguồn ngoài danh sách theo loại nguồn. Cấu hình nguồn và chứng cứ dùng thật là hai kiểm tra riêng. | OQ-25, OQ:L271–283, PR #8–9 |
| Q02 | 14/11 | Chỉ đối soát dữ liệu tổng hợp trong lát thử, không tự tạo dự án để xử lý nhóm mơ hồ. | OQ-26–27, OQ:L286–307, PR #10–11 |
| Q03 | 14/11 | Chỉ giữ trích đoạn ở kênh bật rõ ràng, xét lại khi sửa và che ngay lúc mất quyền. | OQ-28, OQ-30, OQ:L309–318, L345–354 |
| Q04 | 14/11 | Tách đổi quyền khỏi cấp tài khoản và loại tự biểu quyết. Một số cách hiểu về người biểu quyết còn chờ xác nhận. | OQ-29, OQ:L326–334, L852, L1093 |
| Q05 | 15/11 | Tách người nhận xét và người duyệt bản chuẩn, ghi căn cứ cấp và thu hồi. Giữ thẻ quyết định tài liệu trên web. | OQ-31–32, OQ:L364–393, PR #12 |
| Q06 | 15–16/11 | Cho điều phối trình đề xuất riêng. Người trình không biểu quyết cho đề xuất của mình. | OQ-33–35, OQ:L416–465, PR #13 |
| Q07 | 15–16/11 | Mất vai chỉ định phải được nêu rõ. Khi người nhận xét mất quyền đọc, tạm ngưng quyền nhận xét và đánh dấu. | OQ-36–44, OQ:L503–648, PR #13–14 |
| Q08 | 16/11 | Ưu tiên phiếu còn hiệu lực trước nhóm lịch sử khi cắt danh sách quyết định. | OQ-47, OQ:L701–714, DELIVERY-014, PR #14–15 |
| Q09 | 16–18/11 | Chỉ rút khi chưa ai đồng ý. Tự rút thì được trình lại ngay. Người trình xem được giai đoạn của phiếu. | OQ-48–52, OQ:L729–840, PR #16–19 |
| Q10 | 18/11 | Áp S13 cho cả phiếu đổi quyền do quản trị lẫn điều phối trình. Các diễn giải kèm theo vẫn chờ xác nhận. | OQ:L841–852, PR #20 |
| Q11 | 18/11 | Kiểm quyền đọc nháp và chặn xác nhận trên đầu vào cũ. Áp ranh giới dữ liệu trước khi lưu. | OQ-45–46, OQ:L855–865, PR #21–22 |
| Q12 | 18/11 | Kiểm cầu nối từ sự kiện Telegram thật, sửa mất người gửi và dấu gọi bot, theo dõi gửi biên nhận riêng. | DEPLOY-004:1–25, DELIVERY-020:20–32, PR #35 |
| Q13 | 19/11 | Đánh số bản sửa theo đối tượng. Kiểm cả trích dẫn thiếu, thay đổi miền và miền chưa xác định của nháp. | OQ-53–56, OQ:L944–973, DELIVERY-016, PR #24–27 |
| Q14 | 19/11 | Chốt mốc nguồn của hồ sơ phát hành. Tin trả lời đến trước khi tin gốc ghi xong giữ luồng riêng như lúc nhận. | OQ-57–58, OQ:L1011–1064 |
| Q15 | 20–22/11 | Kiểm dữ liệu trước 023, đo khóa dưới 500 ms trên bản sao và phát hiện giao dịch bị hủy dù lệnh kết thúc. | DELIVERY-017–019, OQ:L1090–1103, PR #28–33 |
| Q17 | 22/11 | Tách cầu nối cổng web thành PR riêng, đưa thay đổi từ bản PM 0.8.0 vào nhánh sản phẩm để ra 0.9.0. | OQ:L1104, DELIVERY-020:7–32, PR #34–37 |
| Q18 | 22–23/11 | Bảo toàn luồng bị giữ khi phục hồi và xử lý thiếu số theo quy trình có kiểm soát trước Z4. | OQ-59, OQ:L1092–1102, DELIVERY-021, PR #38–40 |
| Q19 | 25/11 | Mở tạo yêu cầu cho Team Tech ở mọi dự án, tách phân loại tin, duyệt yêu cầu và giao việc. | Chairman 25/11 17:48, OQ:L1110–1123, DELIVERY-022, PR #41–44 |
| Q20 | 25–26/11 | Điều phối theo ủy quyền mở rộng tập người nhận việc, cấp quyền đọc theo việc và xử lý lô chỉ điền chỗ trống. | OQ-60–62, OQ:L1220–1285, DELIVERY-023, PR #45–46 |
| Q21 | 26/11 | Phân biệt trả lời, tệp và gỡ nối nhầm. Giữ lý do cùng dấu vết liên kết cũ. | OQ:L1291–1304, DELIVERY-024, PR #48–50 |
| Q22 | 26/11 | Giới hạn nhắc theo dự án và thời hạn tin. Tách quy tắc lịch nhóm khỏi việc bật đích thực tế. | OQ:L1309–1334, DELIVERY-025, PR #51–52 |
| Q23 | 27/11 | Cố định đường tìm đối tượng SQL, hiện lỗi gốc của migration và giữ mã chính khi tách dòng nhập. | DELIVERY-026–027, PR #53–55, #57–58 |
| Q25 | 28/11–03/12 | Kiểm cây plugin theo thứ tự nạp và quyền thực của dịch vụ. Không xác định được danh tính hay thư mục quét thì dừng. | OQ-63–65, PR #59–63, RUNBOOK-PREFLIGHT.md |
| Q26 | 03–07/12 | Chuyển lỗi nhận sai trạng thái bộ hẹn giờ từ V2 sang đầu V3, buộc sửa trước đóng gói. Tách thẻ trạng thái khỏi bộ sinh số đo. | [Bình luận #64](https://github.com/liberico-ai/ai-together/pull/64#issuecomment-7416659211), PR #65–67, OQ:L1354–1400 |
| Q27 | 06/12 | Đưa yêu cầu Tech qua bot libetech, giữ phạm vi hệ theo tài liệu kiến trúc LIQ. | QĐ-20261206-06 |
| Q28 | 09/12 | Kiểm hai gateway riêng trước và sau nâng cấp, khi quay lui và trên trang trạng thái. Không cộng bù thiếu giữa hai gateway. | PR #68–70, RUNBOOK-098:3–5, §6 và §8 |
| Q29 | 10/12 | Mỗi việc chỉ cập nhật một nơi theo bên giao và nghiệm thu. Dẫn chiếu giữa hai sổ khi cần. | QĐ-20261210-01 |
| Q30 | 10–12/12 | Tách mã nguồn khỏi mã băm bản dựng, kiểm health và phục hồi đúng cấu hình khi quay lui. | PR #71–75, #77, RUNBOOK-098 §4 và §9 |
| Q31 | 11–12/12 | Proxy dừng sạch khi nhận SIGTERM. Cổng 4.6b buộc biên nhận mới, cùng lượt và đúng tuyến. | [Bình luận #76](https://github.com/liberico-ai/ai-together/pull/76#issuecomment-7642681932), PR #76, RUNBOOK-098 §4.6b và §8.2 |
| Q33 | 17–18/12 | Hai nhánh thử #78–79 đóng không gộp. #80–81 được gộp rồi thay đổi hướng. #82 chưa gộp, tránh tích hợp trùng. | PR #78–83, OQ:L1396–1400 |
| Q35 | 18/12 | Dùng bản V4 với đích được phê chuẩn, bỏ age. Giữ bản cục bộ và chỉ bật ngoài máy sau khi kiểm đủ điều kiện. | Chairman 14:11, OQ:L1396–1400, PR #83 |

<a id="cau-mo"></a>
## 5. Câu mở và bất nhất

### Phần chưa khép trong OPEN-QUESTIONS

[Hồ sơ câu hỏi](OPEN-QUESTIONS.md) giữ cả các phương án lịch sử. OQ-01–21 đã có hướng ngày 12/11. OQ-22–24 đã chọn cách chạy bộ chiếu, giới hạn tuyên bố đã kiểm thực tế và chống dùng lại mã thao tác tài liệu khác dự án (OQ:L240–260). Với các mục sau, phân biệt quyết định đã có với bước kiểm còn thiếu.

| Nhóm | Điều cần xác nhận hoặc hoàn tất | Căn cứ |
|---|---|---|
| Lát 2–3 | Đối chiếu các diễn giải OQ-28/29, S5, DOC-16, S11, S15, S32–S34, S51, AGENTS, quyền `doc_approve:*` và giao diện. Có giao đầu mối rà soát, biên bản chốt từng mục chưa rõ nguồn. | OQ:L852, L1093–1103 |
| OQ-45–46, 53–58 | Trước khi mở Z4, kiểm chính sách lưu, che, miền thiếu hoặc đổi, nguồn thiếu mã, bản sửa và nháp cũ bằng đúng vai. Chưa thấy biên nhận cho phép ghi thật. | OQ:L855–865, L944–973, L1011–1064 |
| N6 và N15 | Trước Z4, mã xử lý phải tự lấy các bản sửa từ ngữ cảnh và ghi đè giá trị do mô hình khai. Chốt quy trình sửa thiếu số và khóa khi bảo trì. | OQ:L1051–1064 |
| OQ-59 | Tách cách xử lý luồng bị giữ trước và sau khi mở Z4. Kiểm đường phục hồi bảo toàn luồng bị giữ và quy trình đánh số lại có thẩm quyền. | OQ:L1072–1103, DELIVERY-021 |
| OQ-60–62, Q-GV7-1…6 | Xác nhận ranh giới giữa đề xuất ban đầu và điều chuyển, quyền đọc ngoài dự án, lô điền ô trống, phạm vi vai và các ghi chú sau kiểm. | OQ:L1220–1285 |
| Q-GV5D-1…2, Q-GV5E-1…2 | Tin bị từ chối có trả lời không, che ghi chú ra sao, ai được gỡ và khi nào được nối lại cùng cặp? | OQ:L1287–1304 |
| Q-GV5F-1…7 | Xác nhận quyền bộ chiếu, đổi giờ hay đổi ngày, nghỉ lễ, cách tính GO LIVE, tuổi tin, nhóm chung và danh sách theo dự án. | OQ:L1305–1334 |
| OQ-63, 65 | Đã có kiểm trước cài. Lần cài tiếp theo phải đối chiếu đường quét, thứ tự thắng, người chạy và loại dịch vụ với môi trường thực. | OQ:L1335–1353, PR #59–63 |
| OQ-64 | Chốt nguồn, lược đồ và vị trí siêu dữ liệu bản phát hành. Runbook cũ nay đã có trong repo. | OQ:L1343–1346, DELIVERY-028:90–91 |
| OQ-66 | Ai được xem trang và API trạng thái sau khi thay đổi vai? Mã kiểm quyền tạm chưa đủ làm quyết định chính sách. | OQ:L1358–1361, M01 |
| OQ-67–68 | Cần kiểm biên nhận còn khớp tiến trình sau lượt chạy theo lịch, kể cả khi bản trên đĩa đổi. | OQ:L1362–1369, RUNBOOK-098:4394–4400 |
| OQ-69 | Quy trình nào phục hồi bản trước 033 với gói mới và kiểm lại trigger? | OQ:L1370–1372, DELIVERY-028:90–91 |
| OQ-70 | Ràng buộc tổ chức và quyền tối thiểu của tài khoản quan sát được kiểm đến đâu ở CSDL? | OQ:L1373–1378, DELIVERY-028:90–91 |
| OQ-71 | Xác nhận định dạng thời điểm khởi động, chế độ chạy plugin và thứ tự nâng web khi môi trường đổi. | OQ:L1383–1391, DELIVERY-028:90–91 |
| OQ-72 | Sửa lỗi biên nhận diễn tập, kiểm độc lập, duyệt bật riêng. Chỉ đóng sau hai lần kéo tự động đúng hạn của hai bản khác nhau có ACK khớp SHA, một diễn tập PostgreSQL 16 có ACK khớp SHA, 81 bảng, 0 CSDL tạm và thử trạng thái xanh, đỏ. | OQ:L1396–1400, [hướng dẫn §9–12](RUNBOOK-BACKUP.md#oq72) |

### Những chỗ các nguồn chưa khớp

| Mã | Hai ghi nhận | Cần gì để kết luận |
|---|---|---|
| M01 | Sổ bỏ vai BoM Tech khỏi các bước duyệt. [SPEC-004](SPEC-004-bom-tech-phan-cong.md), [ma trận cũ](BOT-GROUPS-20261126.md#L17-L26), [phiếu tài khoản](../src/server/account-approval.ts#L9-L39) và [đổi người](../src/server/bom.ts#L150-L177) còn tham chiếu ghế hoặc 3/3. | Chairman chốt ma trận thay thế cho từng thao tác, kể cả quyền xem. Dự thảo chưa ký. Tách sửa mã, thử quyền dương và âm rồi cập nhật tài liệu cũ. |
| M02 | Phiên bản kê trong [manifest](../bot-plugin/plugin.yaml#L1-L3) và phiên bản quan sát ở [§8](RUNBOOK-098-20261207.md#L4394-L4400) là hai nguồn khác nhau. | Kiểm lại đúng bản phát hành và tiến trình từng lần. |
| M03 | [Ma trận nhóm](BOT-GROUPS-20261126.md#L7-L15) mô tả khả năng nhận tin chung. [Runbook nhóm](RUNBOOK-GV5-B-POOL.md) có bước bật riêng. | Xác minh EV-12, EV-13 và kênh được phép trước khi dùng. |
| M04 | Có mã lịch nhóm từ 0.9.4. Mốc kiểm §8 ghi tắt đúng cấu hình. | Đối chiếu loại lịch, đích và biên nhận riêng. |

<a id="nguon"></a>
## 6. Nguồn và cách duy trì

**Mốc quét 19/12/2026.** 44 nhánh công khai có 601 commit riêng biệt, trong đó 580 commit thuộc lịch sử nhánh sản phẩm. Đối chiếu mô tả của 83 PR và 47 bình luận. #1 thuộc ứng dụng lab. #47, #56 và #82 chưa gộp ở mốc quét. #23 và #56 thuộc kiểm thử.

- 390/601 commit có dòng đồng tác giả Claude (159 Opus, 144 Fable, 87 Sonnet). Khi tách lịch sử chung với lab và commit gộp bằng `git rev-list --no-merges origin/main..103955ec`, còn 367/431 commit có dấu này (85,2%). Không gán tác giả cho commit chỉ dựa vào tên tài khoản đẩy mã.
- [Bàn giao Claude Code](HANDOFF-CLAUDE-CODE-20261111.md), [năm lát](SLICE-BRIEFS.md), [kết quả kiểm](reviews/), [bản chuyển nhánh](DELIVERY-020-release-0.9.0-20261122.md#L18-L32), [kiểm Antigravity và Codex ở PR #76](https://github.com/liberico-ai/ai-together/pull/76) cho phép đối chiếu cách làm giữa các bên.
- [Lộ trình gốc](https://github.com/liberico-ai/ai-together/blob/103955eca57fea419221c8cbecde30189c048553/docs/IMPLEMENTATION-ROADMAP.md) giữ tên và phạm vi các lát. Câu hỏi thẩm quyền chưa có quyết định thay thế thì ghi chờ quyết. Danh mục phiên nội bộ, tỷ lệ theo gói giao và biên bản sau phát hành được giữ riêng.

**Khi có thay đổi**, giữ mã yêu cầu, ghi dòng quyết định kèm ngày và nguồn, liên kết PR và bản phát hành. Cập nhật trạng thái sau khi có đúng loại bằng chứng. Đánh dấu “chưa rõ nguồn” nếu thiếu căn cứ. Cowork đối chiếu lại câu mở và lộ trình, trình Chairman phần cần quyết định.
