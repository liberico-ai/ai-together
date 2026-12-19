# Lộ trình AI Together

**19/12/2026 · Ưu tiên kiểm chứng cứ diễn tập OQ-72 trước khi bật sao lưu ngoài máy.** Nền web 0.9.8 đã được nghiệm thu. Cần kiểm trạng thái mã và biên nhận chạy riêng cho từng phần.

[Sổ yêu cầu và thiết kế](SO-YEU-CAU-THIET-KE.md) là nơi tra mã yêu cầu, nguồn, quyết định và các chỗ chưa thống nhất. Các mốc dưới đây dùng giờ Việt Nam. Phiên bản ghi trong hồ sơ phát hành chỉ xác nhận phạm vi gói cho đến khi có biên nhận vận hành.

## Thứ tự làm tiếp

| Thứ tự | Việc và điều kiện bắt đầu | Bằng chứng hoàn tất | Căn cứ |
|---|---|---|---|
| 1 | PR nhỏ kiểm diễn tập **VH-06** sau #83. Giới hạn ở thử nghiệm bằng dữ liệu giả. | Kiểm các trường hợp thành công và thất bại, đối chiếu ACK với phiên bản sao lưu rồi kiểm độc lập trước khi bật. | [OQ-72](OPEN-QUESTIONS.md#L1396-L1400), [#83](https://github.com/liberico-ai/ai-together/pull/83) |
| 2 | **VH-05, OQ-72** sau khi PR diễn tập được gộp và Chairman duyệt bật riêng. Giữ bảy bản tại chỗ. | Hai lượt tự kéo đúng hạn trên hai bản khác nhau, ACK khớp SHA từng bản. Diễn tập PostgreSQL 16 có ACK khớp SHA, 81 bảng, 0 CSDL tạm, kiểm cả xanh và đỏ trên `/ops/status`. | [OQ-72](OPEN-QUESTIONS.md#L1396-L1400), [runbook §9–12](RUNBOOK-BACKUP.md#oq72) |
| Trước khi sửa quyền | **HT-04, M01** lập ma trận quyền cho tài khoản, nhận việc, chuyển việc, quyết định và trạng thái. Loại vai BoM Tech khỏi các bước duyệt theo chỉ đạo. | Chairman xác nhận thẩm quyền thay thế. Thử cả trường hợp được phép và bị từ chối trên web và bot. Giữ lịch sử quyết định cũ. Quy chế dự thảo chưa ký. | [Quy chế dự thảo](QUY-CHE-DU-THAO-BOM-TECH.md), [câu mở](SO-YEU-CAU-THIET-KE.md#cau-mo) |
| Trước khi mở rộng | **BT-03, BT-05, TL-04** kiểm riêng điều kiện thu tin nhóm, lịch nhóm và quyền nháp AI. | EV-12 và EV-13 có chứng cứ, kênh được duyệt, thử chống gửi nhầm. Chỉ mở Z4 sau kiểm nguồn, miền, quyền, độ mới của nháp và luồng bị giữ. | [Hướng dẫn nhóm](RUNBOOK-GV5-B-POOL.md), [OQ-59](OPEN-QUESTIONS.md#L1072-L1103), [GV5 F](OPEN-QUESTIONS.md#L1305-L1334) |
| Kế tiếp theo phạm vi | **VH-01–04** rà OQ-64, 69–71, quyền xem trạng thái, biên nhận theo lịch, bản nâng cấp và quay lui. | Từng câu có người quyết, kết quả kiểm đúng môi trường, phiên bản và đường quay lui. Ghi riêng phần sửa sau đợt nghiệm thu cũ. | [DELIVERY-028](DELIVERY-028-ops-backup-release-098-20261207.md#L90-L91), [runbook 1.13](RUNBOOK-098-20261207.md#L3-L5) |

## Mỗi giai đoạn đã đến đâu?

Tên P2 trong kế hoạch PM/BA tháng 11 dùng cho Dev Factory. Khi đối chiếu hồ sơ PM khác, ghi rõ tên chức năng để tránh lẫn các giai đoạn.

| Giai đoạn gốc | Đã có bằng chứng | Còn thiếu để nghiệm thu trọn giai đoạn |
|---|---|---|
| 0 · Nền cục bộ | Web, dữ liệu mẫu bền, quyền, việc, bằng chứng và nhật ký. [Kiểm ngày 08/11](VERIFICATION-002-20261108.md). | Kiểm lại hồi quy khi thay đổi quyền. Kết quả demo giới hạn ở dữ liệu mẫu. |
| 1 · Nền dùng thật | PostgreSQL, tài khoản, phiên, ghép Telegram, đăng ký, phản hồi và danh mục dự án. [DELIVERY-005](DELIVERY-005-team-open-20261110.md), [008](DELIVERY-008-pilot-onboarding-20261111.md). | Cập nhật phân quyền M01 và khép OQ-72 theo tiêu chí riêng. |
| 2A · Tích hợp nguồn và bot | Ca LBRC014 đọc đúng SHA và từ chối chéo nhóm. Đã có IN, outbox, tạo yêu cầu và nhập lô. [Đối soát](TELEGRAM-GROUP-VERIFICATION-20261109T0922.json), [hotfix](DEPLOY-004-pm-intake-hotfix-20261118.md), [GV7](DELIVERY-023-gv7-unlock-092-20261125.md). | Kiểm đủ loại sự kiện và người nhận. Không chuyển bản đối soát thành nghiệm thu. Xác nhận thẻ còn thiếu, tránh cập nhật hai nguồn. |
| 2B · Điểm và dashboard | [SPEC-003](SPEC-003-team-access-evidence-dashboards.md) và [kiểm ban đầu](SPEC-003-VERIFICATION-20261109.json) có thước đo và màn hình. | Rà độ phủ, công thức, kỳ, quyền xem và khả năng giải thích từ cùng bằng chứng. Phê chuẩn riêng trước mọi mục đích KPI hoặc lương. |
| 3 · Vận hành dịch vụ | [Bản 0.9.8](RUNBOOK-098-20261207.md) có kiểm trước cài, quan sát gateway, outbox, sao lưu và phục hồi cục bộ. | Ngoài máy, phục hồi lược đồ cũ, quản lý sự cố, thay đổi, dịch vụ và bảo trì có chứng cứ từng lần. |
| 4 · Dev Factory | [SPEC-008](SPEC-008-PM-operating-loop-20261111.md) và [SPEC-009](SPEC-009-PM-BA-DOCUMENTS-20261111.md) xác định hướng. Chưa rõ nguồn chứng minh kết nối thật. | Hợp đồng sự kiện, chữ ký, xử lý lặp và đường truy một việc từ yêu cầu qua build, kiểm thử, nghiệm thu, phát hành đến bản chạy. |
| 5 · AI hỗ trợ | Sáu hợp đồng kỹ năng và đánh giá mẫu. | Đối chiếu giao tin PM. Chứng minh nguồn, quyền và độ mới trước khi mở nháp AI. Không tự thay phân công, điểm hay lương. |

## Các lát PM/BA và tài liệu

| Lát | Trạng thái theo hồ sơ | Mốc kiểm còn lại |
|---|---|---|
| P1.0 · Sổ dự án và tài liệu | [DELIVERY-010](DELIVERY-010-project-document-registry-20261112.md) ghi mã 013–015, nguồn chính, quyền và bản sửa. | Truy nguồn và bản chuẩn tách nháp cho hai ca mẫu theo [kế hoạch gốc](https://github.com/liberico-ai/ai-together/blob/103955eca57fea419221c8cbecde30189c048553/docs/IMPLEMENTATION-ROADMAP.md#L10-L18). |
| P1.1 · Inbox và outbox | [DELIVERY-011](DELIVERY-011-intake-outbox-20261113.md) ghi mã 016–018. [DEPLOY-004](DEPLOY-004-pm-intake-hotfix-20261118.md) ghi ca thật. | Tách biên nhận, phân loại, tạo việc, từ chối và gửi lặp. Nhóm chung giữ tắt. |
| P1.2 · Rà tài liệu và kỹ năng | [DELIVERY-012](DELIVERY-012-review-skills-20261115.md) có 019–021 và sáu kỹ năng. Sau đó bổ sung quyết định và thứ tự bản sửa 022–023. | Quyền theo bản sửa, thay đổi nguồn và phụ thuộc. Chưa có biên nhận bật Z4. |
| P1.3 · Công bố và tra cứu | Có thiết kế chia sẻ và dashboard. Chưa rõ nguồn xác nhận hoàn tất toàn luồng. | Đúng người, đúng bản chuẩn, thu hồi có hiệu lực và kiểm thông tin hiển thị. |
| P1 mở rộng · Điều hành | [SPEC-008](SPEC-008-PM-operating-loop-20261111.md) mô tả tiến độ, cảnh báo và đề xuất. | Chốt riêng các gói sự cố, năng lực đội, khám phá sản phẩm, chi phí, SLA và điểm giải trình theo SPEC-008. |
| P2 · Dev Factory | Giữ ở giai đoạn 4. | Nhận bằng chứng đã xác minh về đúng bản việc và cập nhật tài liệu qua vòng rà soát. |

## Dấu mốc phát hành

| Thời điểm 2026 | Điều có thể xác nhận |
|---|---|
| 08–11/11 | Từ demo đến tài khoản và bot pilot, mở đăng ký 0.5.0, ứng viên 0.6.0, [danh mục 0.7.0](DELIVERY-007-team-catalog-20261111.md) rồi 0.7.1 theo [DELIVERY-008](DELIVERY-008-pilot-onboarding-20261111.md#L7-L12). [README](../README.md) giữ bối cảnh từng mốc. |
| 18–23/11 | 0.8.0 chạy từ nhánh phát hành PM, cầu nối 0.3.2. [DELIVERY-020](DELIVERY-020-release-0.9.0-20261122.md#L18-L32) đối chiếu bảy commit chuyển sang nhánh sản phẩm, có hai commit hồ sơ gộp. 0.9.0 thêm 022–023. |
| 25–27/11 | 0.9.1–0.9.2 mở tạo việc và nhập lô. 0.9.3–0.9.4 bổ sung trả lời, liên kết và lịch nhóm. 0.9.5–0.9.7 sửa SQL, lỗi migration và bố cục nhập. Xem DELIVERY-022–027, PR #55. Không suy từng phiên bản trung gian đều được cài độc lập. |
| 09–12/12 | 0.9.8 đạt 5/5. Biên bản proxy và các bước kiểm sau phát hành xem [runbook](RUNBOOK-098-20261207.md#L3-L5). |
| 17–18/12 | [#83](https://github.com/liberico-ai/ai-together/pull/83) thay phương án cũ của OQ-72. Chưa đủ bằng chứng vận hành để đóng mục này. |

## Căn cứ giữ lại

[Bản lộ trình tại 103955ec](https://github.com/liberico-ai/ai-together/blob/103955eca57fea419221c8cbecde30189c048553/docs/IMPLEMENTATION-ROADMAP.md) lưu nguyên kế hoạch năm lát, đối chiếu AiTogether cũ, cổng dùng thật và các hạng mục mở rộng. Ưu tiên tài liệu và quản lý dự án trước tích hợp Factory. Kế thừa mô hình dự án, hoạt động, tài liệu, cách ghi nguồn và giải thích điểm. Chưa có bằng chứng lab đã dừng hoặc mất dữ liệu. Muốn chuyển nguồn phải có ánh xạ, đối soát, chủ dữ liệu và đường quay lui.

Khi kiểm một bản mới, phân biệt kết quả demo, PostgreSQL thử, Telegram thật và biên nhận triển khai. Kiểm phạm vi tổ chức, dự án, thao tác, xuất dữ liệu, thông báo và khả năng phục hồi. Các hướng tài sản, trực vận hành, hợp đồng, SSO/MFA, kiểm tải và kiểm an toàn độc lập vẫn cần phạm vi và tiêu chí riêng.
