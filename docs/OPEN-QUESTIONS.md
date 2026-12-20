# AI Together · Sổ câu hỏi và quyết định thiết kế

Bản công khai ngày 19/12/2026, làm rõ cách diễn đạt ngày 20/12/2026. Tra theo mã OQ để biết hướng đã chọn, giới hạn áp dụng và việc còn phải kiểm chứng. [Sổ yêu cầu và thiết kế v0.1](SO-YEU-CAU-THIET-KE.md) ghi tình trạng từng tính năng ở §2, quyết định theo ngày ở §4 và các điểm chưa thống nhất ở §5.

**Quyền duyệt đang được rà lại.** Chỉ đạo ngày 18/12 bỏ vai BoM Tech khỏi các bước duyệt. Các quy tắc tháng 11 giữ nguyên như đã quyết. Việc còn áp dụng chúng sau chỉ đạo 18/12 chờ chốt tại M01.

**Cách tra cứu.** Bản đầy đủ trước rút gọn gồm 1.400 dòng, lưu trong lịch sử Git tại commit `32ac963b`. Cột “Dòng cũ” và mọi dẫn chiếu `docs/OPEN-QUESTIONS.md:NNN` hoặc “khối cuối tệp” lập trước 19/12 tra theo bản đó hoặc theo commit lúc lập. Khi trích dẫn mới, dùng mã và liên kết đến mục, ví dụ [OQ-29](#oq-29).

OQ là câu hỏi thiết kế. Trong sổ v0.1, Q kèm hai chữ số là quyết định, M là điểm cần đối chiếu. Q-GV là câu hỏi bổ sung theo đợt giao việc. Một hướng đã chọn vẫn có thể cần nghiệm thu.

## Dự án, tài liệu và tiếp nhận

Ngày 12/11 thống nhất hướng cho 21 câu hỏi đầu tiên. ADR-002 bản 1.1 đã được ký cùng ngày. Phân biệt phê duyệt thiết kế với xác nhận dữ liệu thực tế.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-01"></a>**OQ-01** | Căn cứ cho sổ dự án | Dùng ADR-002 bản 1.1 đã ký làm căn cứ cho thay đổi lược đồ. Trạng thái dự thảo trước khi ký đã hết hiệu lực. | 40–48 |
| <a id="oq-02"></a>**OQ-02** | Phạm vi ADR | Bao gồm sổ dự án, kênh, sự kiện nguồn, tiếp nhận và hàng gửi. Quyền ghi sự kiện bắt đầu ở giai đoạn tiếp nhận. | 49–57 |
| <a id="oq-03"></a>**OQ-03** | Nhãn phiên bản | Lấy số phiên bản từ một nguồn. Thiết kế cầu nối dùng ba nhãn “đã cấu hình”, “đã kiểm thực tế” và “chưa nối luồng ghi”. Điều kiện xác minh theo [OQ-23](#oq-23). | 58–66 |
| <a id="oq-04"></a>**OQ-04** | Miền báo cáo | Tách miền báo cáo khỏi tổ chức và quyền dự án. Người có thẩm quyền xác nhận ánh xạ có nguồn. AI không đề xuất hay tự gán. Khi thiếu ánh xạ đã xác nhận, hiện “Chưa xác nhận” và không cộng vào bất kỳ tổng nào. | 67–75 |
| <a id="oq-05"></a>**OQ-05** | Nháp và bản chuẩn | Dùng hai con trỏ riêng. Khi chưa có bản được duyệt, hiện “Chưa có”. Giữ trạng thái chờ nếu thiếu nguồn gốc. | 76–84 |
| <a id="oq-06"></a>**OQ-06** | Việc chưa đối soát | Ở bước tiếp nhận ban đầu, giữ tham chiếu nguồn với nhãn “chưa đối soát”, chưa tạo việc Z1. Người quản lý dự án xác nhận ánh xạ trước khi cấp mã việc. | 85–93 |
| <a id="oq-07"></a>**OQ-07** | Lưu bản chụp | Trước khi thí điểm, chốt quyền truy cập nguồn, thời hạn lưu và thử phục hồi kho bản chuẩn thành công ít nhất một lần. Khi chưa đủ, chỉ quản lý chỉ mục, tham chiếu và nháp, ghi mức kiểm chứng mã băm. Chưa đóng băng, tải lên, duyệt hay công bố bản chuẩn thật. Xem [§5, OQ-07](SO-YEU-CAU-THIET-KE.md#cau-mo). | 94–102 |
| <a id="oq-08"></a>**OQ-08** | Quyền của bot | Bot tra cứu chỉ có quyền đọc. Dịch vụ tiếp nhận dùng danh tính máy riêng với quyền ghi giới hạn theo thao tác. Sửa `AGENTS.md` là đề xuất riêng do Chairman thực hiện, chưa được áp dụng theo quyết định này. | 103–111 |
| <a id="oq-09"></a>**OQ-09** | Hai đường nhận tin | Sổ ticket vẫn quản lý trạng thái ticket. Chứng minh cùng một tin nhóm thật đến cả inbox và plugin priority1. Chờ Chairman duyệt trước khi đối soát thật bằng tay với hai bản kê do mỗi bên tự xuất. Không đạt thì dừng và trình lại Chairman, giữ nguyên priority1. Xem [§5, OQ-09](SO-YEU-CAU-THIET-KE.md#cau-mo). | 112–120 |
| <a id="oq-10"></a>**OQ-10** | Tin có tệp | Nhận tin qua tuyến ký riêng trong vùng bị proxy chặn. Với tệp, chỉ truyền con trỏ và mã băm. Giới hạn loại và kích thước tệp là đề xuất đã qua kiểm tra kỹ thuật, còn chờ duyệt thành chính sách. | 121–129 |
| <a id="oq-11"></a>**OQ-11** | Gửi phản hồi | Gateway kéo tin từ hàng gửi và trả biên nhận. Giữ cấu hình gateway, không đổi privacy mode. Ánh xạ đề xuất chưa kích hoạt. Kiểm nhóm, chủ đề và quyền nhận rồi dừng chờ duyệt trước khi gửi thật. | 130–138 |
| <a id="oq-12"></a>**OQ-12** | Kiểm luồng tài khoản | Kiểm riêng tin nhắn trực tiếp tự động có biên nhận, phiếu đổi quyền và UAT với hai người thực sự bỏ phiếu. UAT thật cần được duyệt riêng. Đối chiếu M01 trước khi áp dụng. | 139–147 |
| <a id="oq-13"></a>**OQ-13** | Bộ ca quản lý dự án | Giữ tám ca PM riêng với các ca tiếp nhận thật. Phạm vi ban đầu gồm XI-01, XI-07 và XI-08. Hoãn XI-02 đến XI-06. | 148–156 |
| <a id="oq-14"></a>**OQ-14** | Kỹ năng AI | Khi chưa đủ điều kiện, chỉ thử sáu kỹ năng bằng đầu ra giả lập, không gọi mô hình và không cấp khóa cho pipeline AI. Trước khi bật Z4, phải kiểm mã, thiết kế danh tính AI riêng và áp migration tương ứng. Chairman duyệt bảng phân loại dữ liệu cho từng mô hình và chốt nơi chạy kỹ năng cùng bảng đó. Việc bật Z4 cần quyết định riêng của Chairman. Xem [§5, OQ-14](SO-YEU-CAU-THIET-KE.md#cau-mo). | 157–165 |
| <a id="oq-15"></a>**OQ-15** | Nghiệm thu công việc | Đã chọn (a). Giữ và kiểm hồi quy chia lại việc 3/3 cùng ba sự kiện riêng là đóng ticket, chấp nhận kỹ thuật và nghiệm thu nghiệp vụ. Không mở rộng nghiệm thu sang bằng chứng phi mã, không thêm migration cho bảng `evidence`. Đối chiếu M01. | 166–174 |
| <a id="oq-16"></a>**OQ-16** | Phụ thuộc tài liệu | Trước hết lưu liên kết và đánh dấu cần xem lại. Sau đó mới truy tác động và thông báo. Mỗi bước giữ quyền đọc của dự án. | 175–183 |
| <a id="oq-17"></a>**OQ-17** | Đánh giá cá nhân | Hiển thị công việc và độ phủ bằng chứng. Giữ điểm nháp để tham khảo. Quyết định này không cho phép tính điểm chính thức, đánh giá KPI hay tính lương từ điểm nháp. Cách tính, người được xem và mục đích sử dụng chính thức còn chờ chốt. | 184–192 |
| <a id="oq-18"></a>**OQ-18** | Quản lý sự cố | Soạn và duyệt SPEC-010 cùng ADR-003 trước khi phát triển sau đợt thử. Đối chiếu phạm vi thực tế theo CV-09. | 193–201 |
| <a id="oq-19"></a>**OQ-19** | Phiên bản đang chạy | Thông tin dịch vụ tự khai chỉ dùng báo cáo. Chốt danh mục dịch vụ và nguồn quan sát độc lập để xác nhận bản thực sự chạy. | 202–210 |
| <a id="oq-20"></a>**OQ-20** | Quay lui lược đồ | Từ migration 013, bắt buộc có kịch bản quay lui ngoài đường chạy tự động và thử trên bản sao. Không viết bù cho 001–012. Quay lui dữ liệu thật cần phê duyệt riêng. | 211–219 |
| <a id="oq-21"></a>**OQ-21** | Bộ mẫu tài liệu | Quản lý T0–T6 theo phiên bản và mã băm. Hệ thống giữ chỉ mục. Cài kỹ năng cho bot là bước riêng. | 220–232 |

## Nguồn, quyền đọc và phạm vi dự án

Các quyết định 12–14/11 tương ứng với nền tảng tra cứu và tiếp nhận. Đối chiếu Q01–Q04 và Q10 khi kiểm quyền.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-22"></a>**OQ-22** | Cập nhật chỉ mục | Chỉ tác nhân vận hành được chạy bộ chiếu chỉ mục, bằng tay hoặc theo lịch. Giao diện hiển thị thời điểm chiếu. Phải dừng chờ duyệt triển khai trước khi thêm lịch tự chạy. Tách quyền này khỏi quyền dùng ứng dụng. | 233–242 |
| <a id="oq-23"></a>**OQ-23** | Bằng chứng cầu nối | Ở lát đầu, chỉ dựng mô hình ba trạng thái. Cấu hình không đủ để ghi “đã kiểm thực tế”. Chỉ dùng nhãn này khi có bằng chứng quan sát độc lập từ đường nhận thật. Kiểm riêng biên nhận gửi và kết quả nghiệp vụ. | 243–252 |
| <a id="oq-24"></a>**OQ-24** | Mã thao tác tài liệu | Với lệnh tài liệu, mã thao tác là duy nhất theo tenant và người thao tác trên mọi dự án. Sau khi kiểm tra quyền ghi và tính hợp lệ của dữ liệu đầu vào, nếu gửi lại đúng yêu cầu và đọc được bản ghi thao tác cũ thì dùng lại kết quả đã lưu. Tại bước kiểm mã thao tác, dùng lại mã cho dự án khác, đổi nội dung hoặc không thấy bản ghi cũ do phân quyền đều trả xung đột 409. | 253–262 |
| <a id="oq-25"></a>**OQ-25** | Liên kết nguồn | Danh sách tên máy chủ được phép cho từng loại nguồn cố định trong mã. Thay đổi phải qua PR và đánh giá. Với liên kết mở được, kiểm khi đăng ký và mỗi lần mở, chỉ chấp nhận tên khớp chính xác, không nhận tên miền con hay cổng riêng. Địa chỉ trong bản sửa chỉ hiển thị dạng chữ, không mở được nên ngoài phạm vi kiểm này. Kiểm riêng cấu hình và bằng chứng truy cập thực tế. | 263–278 |
| <a id="oq-26"></a>**OQ-26** | Đối soát ticket | Thử bằng dữ liệu giả lập. Chỉ tiến hành đối soát thật sau khi Chairman duyệt. Mỗi bên tự xuất bản kê để đối soát thủ công. Không đạt thì dừng, trình lại và giữ nguyên priority1. Không tự nhập trạng thái từ sổ khác. | 279–289 |
| <a id="oq-27"></a>**OQ-27** | Kênh nhiều dự án | Đường tiếp nhận trực tiếp chỉ nhận nhóm gắn đúng một dự án. Nhóm gắn từ hai dự án trở lên bị từ chối và không lưu gì cho đến khi tách cấu hình. Đường phân loại nhóm chung xem [OQ-61](#oq-61). | 290–301 |
| <a id="oq-28"></a>**OQ-28** | Lưu trích đoạn | Ngày 14/11, Chairman quyết khai cờ lưu trích theo từng nhóm, độc lập với nhãn miền. Cấu hình vận hành cấp cờ. Nhóm thật phải chờ duyệt, không cấp cờ cho nhóm thuộc miền hạn chế. Xem [hai cách áp dụng còn chờ xác nhận](#luu-trich). | 302–318 |
| <a id="oq-29"></a>**OQ-29** | Đổi quyền tài khoản | Ngày 14/11, Chairman quyết đổi quyền cần một thành viên BoM trong danh sách đã chốt đồng ý (Q04). Cấp lần đầu vẫn cần Chairman và một thành viên BoM. Theo cách kiểm trong mã, khi mở phiếu phải có ghế Chairman và ít nhất một ghế BoM đủ điều kiện. Tài khoản giữ ghế phải đang hoạt động, đã kích hoạt và đã ghép Telegram. Theo S13, với mọi phiếu đổi quyền, lá đồng ý của Chairman không tính, lá từ chối đóng phiếu. Xem [ba quy tắc còn chờ xác nhận](#xac-nhan-doi-quyen) và [giới hạn với người trình](#oq-35). Việc còn áp dụng sau chỉ đạo 18/12 chờ M01. | 319–337 |
| <a id="oq-30"></a>**OQ-30** | Chính sách thay đổi | Xét chính sách tại từng lần sửa. Khi quyền bị thu hẹp, ẩn ngay nội dung không còn được phép hiện và giữ nguyên bản ghi bất biến. Quy trình xóa hoặc che có người duyệt sẽ được thiết kế riêng ở đợt sau. | 338–355 |

<a id="luu-trich"></a>
### Áp dụng cờ lưu trích theo OQ-28

Hai cách hiểu của phiên điều phối còn chờ xác nhận theo phân công ngày 22/11.

1. Nhóm chưa khai cờ chỉ giữ con trỏ và mã băm.
2. Dự án đã ánh xạ vào miền hạn chế luôn chỉ giữ con trỏ và mã băm, kể cả khi nhóm có cờ lưu trích.

Khi chưa có ánh xạ, cờ nhóm quyết định việc lưu trích. Vẫn phải bảo vệ dữ liệu hạn chế ngay từ lúc cấu hình nhóm. Đầu mối và thời điểm mở đường ghi ánh xạ còn chờ chốt.

<a id="xac-nhan-doi-quyen"></a>
### Ba quy tắc đổi quyền còn chờ xác nhận

Theo [§5, OQ-29](SO-YEU-CAU-THIET-KE.md#cau-mo), ba quy tắc trong mã còn chờ xác nhận theo phân công ngày 22/11. Phạm vi của từng đầu mối chưa chốt.

1. Người được đổi quyền không tự bỏ phiếu cho mình. Quy tắc dành cho người trình nằm ở [OQ-35](#oq-35).
2. Phiếu có hạn 48 giờ.
3. Nếu chưa có lá đồng ý hợp lệ và S13 chưa đóng phiếu, một thành viên BoM từ chối vẫn để phiếu chờ khi còn thành viên chưa bỏ phiếu. Phiếu đóng khi tất cả thành viên BoM trong danh sách đã chốt đều từ chối.

## Nhận xét, duyệt tài liệu và quyền xem

Các lựa chọn ngày 15–16/11 áp dụng theo dự án và loại tài liệu. Q05–Q07 ghi căn cứ phân quyền. Các phiếu cấp quyền còn chịu điều kiện M01.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-31"></a>**OQ-31** | Phân vai | Quy tắc gốc là “Manager + phiếu BoM”. Điều phối dự án chỉ định người nhận xét. Quyền duyệt bản chuẩn cần phiếu đổi quyền theo [OQ-29](#oq-29). Cấm tự chỉ định, phải nêu loại tài liệu. Việc còn áp dụng sau chỉ đạo 18/12 chờ M01. | 356–384 |
| <a id="oq-32"></a>**OQ-32** | Kênh quyết định | Chỉ quyết định trên web cho cả thẻ nhận xét và thẻ 3/3. Mỗi lệnh phải nêu đúng một thẻ còn hiệu lực. Từ chối thẻ hết hiệu lực và câu trả lời “yes” qua chat. Phần Telegram để đợt sau. Quy tắc 3/3 chờ đối chiếu M01. | 385–407 |
| <a id="oq-33"></a>**OQ-33** | Người trình phiếu | Điều phối dự án được trình phiếu cấp quyền duyệt bản chuẩn cho thành viên cùng dự án, không tự trình cho mình. Ghi căn cứ và người trình. Giữ người bỏ phiếu, cách đếm và hạn như [OQ-29](#oq-29). Sau biểu quyết, chỉ quản trị tài khoản áp quyền. Đối chiếu M01. | 408–432 |
| <a id="oq-34"></a>**OQ-34** | Thu hồi quyền nhận xét | Mọi điều phối của dự án đều có thể thu hồi nếu ghi căn cứ. Thu hồi có hiệu lực ngay từ lệnh kế tiếp. Giữ nguyên các quyết định và nhận xét đã ghi. Giữ dấu vết cấp và thu hồi. | 433–455 |
| <a id="oq-35"></a>**OQ-35** | Xung đột vai trò | Trên đường trình của điều phối dự án, người trình không được bỏ phiếu cho đề xuất của mình. Loại ghế của họ khỏi danh sách biểu quyết đã chốt, kể cả khi họ giữ ghế BoM. Cần ít nhất một ghế BoM khác. Việc còn áp dụng sau chỉ đạo 18/12 chờ M01. | 456–494 |
| <a id="oq-36"></a>**OQ-36** | Rút và hủy | Người trình tự rút phiếu của mình. Quản trị tài khoản hủy bằng lệnh riêng, không đổi phiên bản tài khoản và không ảnh hưởng đến phiên đăng nhập của thành viên. Cả hai phải ghi lý do và tuân theo [OQ-48–52](#oq-48). | 495–512 |
| <a id="oq-37"></a>**OQ-37** | Người trình mất vai | Phiếu vẫn có thể được áp dụng. Hiển thị rõ việc thay đổi vai của người trình để người quyết định biết. | 513–529 |
| <a id="oq-38"></a>**OQ-38** | Trình cho điều phối khác | Được trình cho điều phối khác trong cùng dự án. Phiếu phải báo rõ vai trò này cho người bỏ phiếu. Cấm tự trình cho mình. Vẫn cần một ghế BoM đồng ý và quản trị tài khoản áp quyền. Đối chiếu M01. | 530–553 |
| <a id="oq-39"></a>**OQ-39** | Người chỉ định mất vai | Quyền nhận xét đã cấp tiếp tục có hiệu lực. Cảnh báo cho điều phối đang quản lý dự án. | 554–570 |
| <a id="oq-40"></a>**OQ-40** | Người nhận xét mất quyền đọc | Đánh dấu và tạm ngưng quyền nhận xét tới khi người đó có lại quyền đọc. Vẫn tôn trọng quyết định thu hồi. | 571–587 |
| <a id="oq-41"></a>**OQ-41** | Xem căn cứ ủy quyền | Điều phối xem đầy đủ. Người được chỉ định xem căn cứ của mình. Người đọc khác chỉ thấy phân công theo loại tài liệu. | 588–604 |
| <a id="oq-42"></a>**OQ-42** | Một người nhiều tài khoản | Quản trị tài khoản và người bỏ phiếu có trách nhiệm bảo đảm mỗi người chỉ có một tài khoản. Hệ thống kiểm theo tài khoản, chưa xác minh được một người có dùng nhiều tài khoản hay không. | 605–624 |
| <a id="oq-43"></a>**OQ-43** | Xem cảnh báo | Chỉ điều phối thấy cảnh báo người chỉ định đã mất vai. Giữ riêng quyền xem căn cứ của đương sự. | 625–640 |
| <a id="oq-44"></a>**OQ-44** | Danh sách người duyệt | Người có quyền đọc mục Review của dự án được xem mã người duyệt và loại tài liệu họ được duyệt trong dự án đó. Danh sách này không hiển thị nội dung căn cứ cấp quyền. | 641–660 |

## Độ tin cậy của nháp và trạng thái phiếu

Quyết định về phiếu ngày 16/11 và về nháp ngày 18/11 bổ sung cho các câu hỏi ban đầu. Xem Q08–Q11.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-45"></a>**OQ-45** | Đọc nháp AI | Xét lại quyền trên nguồn mỗi lần đọc. Chỉ người có quyền xác nhận mới được xem nội dung tương ứng. Chặn ghi nháp khi miền chỉ cho phép tham chiếu. | 661–676 |
| <a id="oq-46"></a>**OQ-46** | Đầu vào đã đổi | Mốc đối chiếu là “bản mới nhất nháp nêu”. Giữ nháp để rà lại và chặn xác nhận nếu tài liệu có bản mới hơn hoặc luồng có tin hay bản sửa mới hơn mốc tương ứng. Xem [OQ-53](#oq-53) và [OQ-57](#oq-57). | 677–688 |
| <a id="oq-47"></a>**OQ-47** | Thứ tự phiếu | Trên màn hình Quyết định, xếp các thẻ 3/3 còn biểu quyết được lên trước, mới tạo trước. Các phiếu đã đóng xếp theo giờ đóng, mới nhất trước. Nhóm triển khai dùng giờ hết hạn cho phiếu quá hạn chưa đóng. Lấy tối đa 30 thẻ 3/3 sau khi xếp. Đối chiếu M01. | 689–719 |
| <a id="oq-48"></a>**OQ-48** | Trình lại | Mỗi người trình tối đa 10 lần/giờ. Tự rút thì được trình lại ngay trong hạn mức. Khi phiếu bị quản trị hủy hoặc đóng vì bị từ chối, kể cả khi Chairman từ chối theo S13, cùng cặp người trình và người được cấp phải chờ 24 giờ từ lúc đóng. Xem [cách phiên xử lý hết hạn và đổi tài khoản](#cho-trinh-lai). Đối chiếu M01. | 720–757 |
| <a id="oq-49"></a>**OQ-49** | Phạm vi hủy | Thao tác hủy riêng của quản trị tài khoản chỉ áp dụng cho phiếu do điều phối trình theo quy trình này. | 758–777 |
| <a id="oq-50"></a>**OQ-50** | Người trình đổi vai | Người trình mất vai điều phối vẫn được xem phiếu mình trình và rút theo [OQ-51](#oq-51) nếu còn là thành viên dự án với tài khoản đã kích hoạt và đang hoạt động. Nếu đã rời dự án, chuyển việc hủy cho quản trị tài khoản. Trình phiếu mới vẫn cần vai điều phối. | 778–801 |
| <a id="oq-51"></a>**OQ-51** | Đã có người đồng ý | Người trình chỉ được rút khi phiếu còn chờ và chưa có ghế BoM đồng ý. Quản trị tài khoản được hủy cả phiếu đang chờ lẫn phiếu đã đủ biểu quyết nhưng chưa áp quyền, trong phạm vi [OQ-49](#oq-49). Đối chiếu M01. | 802–822 |
| <a id="oq-52"></a>**OQ-52** | Theo dõi phiếu | Với phiếu mình trình còn hiệu lực, người trình thấy giai đoạn chờ biểu quyết hoặc đủ phiếu chờ áp quyền. Danh sách này không nêu ghế nào đã đồng ý. | 823–840 |

<a id="cho-trinh-lai"></a>
### Cách tính thời gian chờ trình lại

[OQ-48](#oq-48) đã chốt mốc tính từ lúc đóng. Với phiếu hết hạn tự nhiên hoặc mất hiệu lực do phiên bản tài khoản thay đổi, phiên triển khai áp dụng thêm các quy tắc sau.

- Phiếu hết hạn hoặc đã được đánh dấu đóng vì tài khoản đổi thì chờ 24 giờ từ lúc đóng.
- Nếu tài khoản của người được cấp đã đổi nhưng phiếu chưa được đánh dấu, người trình không thể rút. Cặp này bị chặn tới 24 giờ sau hạn phiếu, có thể tới 72 giờ từ lúc mở. Nếu hệ thống đánh dấu trước đó, tính 24 giờ từ lúc đánh dấu. Giới hạn theo cặp này không áp dụng cho đường trình của quản trị tài khoản.

## Nguồn của nháp và phục hồi luồng tin

Các hướng ngày 19–22/11 đặt điều kiện trước khi bật AI. Xem Q13–Q15 và Q18. Việc có mã xử lý từng trường hợp vẫn cần kiểm chứng bằng đúng vai.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-53"></a>**OQ-53** | Mốc đối chiếu | Theo C1 đã được Chairman xác nhận, ghi số bản của từng tin được trích và so với bản mới nhất khi xác nhận. Trước khi bật Z4, phải đáp ứng N6. Mã xử lý tự lấy số bản từ ngữ cảnh đã cung cấp và ghi đè giá trị mô hình khai trước khi nộp nháp. Dùng số thứ tự theo luồng do cơ sở dữ liệu cấp. Nếu nguồn đã có phiên bản mà nháp thiếu mốc, chặn xác nhận. Xem [§5, kiểm nguồn trước Z4](SO-YEU-CAU-THIET-KE.md#cau-mo). | 872–883 |
| <a id="oq-54"></a>**OQ-54** | Miền bị siết quyền | Khi dự án chuyển sang miền hạn chế, tạm giữ bản đã lưu, che nội dung và chặn xác nhận. Đã chọn bổ sung lệnh có kiểm soát để xóa trắng nội dung và câu hỏi của nháp, giữ định danh và mã băm. Cần migration điều chỉnh quy tắc bất biến, thực hiện cùng thiết kế danh tính AI. | 884–898 |
| <a id="oq-55"></a>**OQ-55** | Tin thiếu dẫn nguồn | Tạm che và chặn xác nhận mọi nháp của dự án có nội dung tin không còn được phép hiện, tới khi có thiết kế luồng AI. Đích trước Z4 là che và giữ nháp ứng viên nếu bất kỳ phiên bản nào của tin trong luồng chứa nội dung đã lưu nhưng nay không được hiển thị, kể cả khi nháp không trích tin đó. Loại nội dung tin khỏi đầu vào soạn nháp tài liệu. Khi thiết kế thay cách chặn toàn dự án, phiên PR lưu ý phải nêu lại trường hợp nháp ứng viên chứa nội dung bị che của luồng khác cùng dự án để xin quyết định hoặc mở câu hỏi mới. Chairman chưa quyết riêng trường hợp này. | 899–913 |
| <a id="oq-56"></a>**OQ-56** | Chưa xác định miền | Theo quy tắc tạm, việc thiếu ánh xạ chưa tự chặn nháp. Chỉ chặn theo miền khi đã có ánh xạ vào miền hạn chế. Đã chọn xử lý dự án chưa ánh xạ như miền chỉ lưu con trỏ đối với nháp AI. Từ chối ghi, che khi đọc và chặn xác nhận tới khi có ánh xạ cho phép. Thực hiện cùng thiết kế danh tính AI. | 914–923 |
| <a id="oq-57"></a>**OQ-57** | Hồ sơ phát hành | Chỉ dùng nội dung bản chuẩn. Nếu bản mới nhất chưa duyệt, nháp phải nêu cả bản đó qua con trỏ chỉ gồm mã bản, mã tài liệu và số phiên bản. Không kèm nội dung, tóm tắt hay mã băm. Bản mới trình sau khi viết nháp làm nháp bị giữ dù bản chuẩn không đổi. | 997–1033 |
| <a id="oq-58"></a>**OQ-58** | Trả lời đến trước | Khi tin gốc chưa ghi xong, giữ luồng riêng đã lập lúc nhận câu trả lời. Tin trả lời ở luồng riêng không làm nháp của luồng gốc bị giữ. Đây là giới hạn của phép kiểm độ mới. Kiểm lại thứ tự bằng dữ liệu từ hệ thống. | 1034–1045 |
| <a id="oq-59"></a>**OQ-59** | Luồng thiếu số | Hồ sơ ngày 22/11 ghi là quyết định của Chairman theo lời người dùng chuyển. Phiên điều phối không xác minh được tác giả đoạn chuyển. Xem [ba trường hợp và điều kiện còn thiếu](#phuc-hoi-023) về đánh số, phục hồi sau 023 và nháp ứng viên chưa quyết ở bản trước 023. | 1072–1083 |

<a id="phuc-hoi-023"></a>
### Ba trường hợp phục hồi theo OQ-59

| Trường hợp | Quyết định | Phần cần kiểm |
|---|---|---|
| (a) Luồng thiếu số | Khi Z4 chưa bật, người vận hành áp lại 023 trong cửa sổ bảo trì, mỗi lần phải được Chairman duyệt. Trước khi bật Z4 phải có kịch bản riêng chỉ đánh số bản còn thiếu dưới khóa dòng đếm. | Kịch bản còn thiếu, cần kiểm cơ sở dữ liệu và bảo mật. Từng lần chạy phải do vai trò được chỉ định duyệt. Vai trò chịu trách nhiệm và nơi ghi vết chưa chốt. |
| (b) Bản lưu sau 023 | Phục hồi nguyên trạng, dịch vụ chạy và luồng vẫn bị giữ như ở nguồn. Gỡ theo (a). | PR #39 đã sửa mã N4 và hướng dẫn để đếm bản thiếu số theo dự án thay vì dừng dịch vụ. Cần kiểm phục hồi đầu cuối bảo toàn luồng bị giữ. |
| (c) Bản lưu trước 023 còn nháp ứng viên chưa quyết | Dừng áp 023. Quyết định nháp tại nguồn rồi sao lưu lại. Nếu mất nguồn, chỉ phục hồi vào lược đồ 022, giải quyết nháp xong mới áp 023. | Giữ điều kiện dừng hiện có. Không tự loại nháp khi nạp. |

Xem [§5, N6, N15 và OQ-59](SO-YEU-CAU-THIET-KE.md#cau-mo) trước khi bật Z4.

## Từ yêu cầu đến công việc

**Thẩm quyền của OQ-60, OQ-61 và OQ-62.** Cowork quyết theo ủy quyền của Chairman ngày 25/11/2026 lúc 17:48. Chairman có thể thay đổi các quyết định này. Biên nhận tin chỉ xác nhận đã tiếp nhận. Xem Q19–Q23, M01 và M03.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-60"></a>**OQ-60** | Giao việc lần đầu | Thành viên Team Tech được gửi yêu cầu và nhận việc ở mọi dự án, kể cả khi chưa có tư cách thành viên dự án hoặc vai `engineer`. Họ được đăng nhập, xem danh mục, xem yêu cầu của mình và thực hiện các thao tác trên việc được giao. Xem [quy tắc duyệt và giao việc](#duyet-giao-viec) và M01. | 1143–1173 |
| <a id="oq-61"></a>**OQ-61** | Nhóm chung | B1–B5 đều chọn (1). Xem [quy tắc cho từng loại nhóm](#nhom-chung). Giữ tiếp nhận nhóm chung tắt theo M03. B6 chuyển sang đợt sau. Theo Q21, khi gỡ liên kết sai, chỉ gỡ đúng cặp, ghi lý do và giữ dấu vết cũ. | 1174–1189 |
| <a id="oq-62"></a>**OQ-62** | Nhập hàng loạt | PM chọn bản nguồn khi xem trước, xác nhận rồi mới nhập. Dùng lô đầu tiên để chốt xác nhận nguồn EV-10. Chống lặp theo mã việc và tham chiếu nguồn. Để trống và gắn cờ ngày mơ hồ, không đoán. Giữ nguyên bảng nguồn. Về quản trị Z1, giữ nguyên `AGENTS.md` và ghi vùng dữ liệu trong từng kế hoạch. Đề xuất sửa dòng Z1 được chuẩn bị trong PR nháp riêng, không merge. Xem [quy tắc nhập và bảo vệ dữ liệu](#nhap-lo). | 1190–1219 |

<a id="duyet-giao-viec"></a>
### OQ-60 · Duyệt và giao việc

- Duyệt lần đầu cần một ghế khác người tạo. Theo quyết định tháng 11, một trong ba thành viên BoM Tech có thể duyệt ở mọi dự án, kể cả dự án chưa có ghế. Duyệt trên web không cần ghép Telegram. Việc còn áp dụng sau chỉ đạo 18/12 chờ M01.
- Khi duyệt riêng, người duyệt được điền chỗ trống và đổi người thực hiện đã đề xuất, kể cả giao cho thành viên BoM. Không ai được tự mở quyền dự án. Người duyệt chỉ được tự nhận nếu đã là thành viên dự án. Nếu chưa, họ phải giao cho người khác đủ điều kiện. Người thực hiện phải khác người nghiệm thu. Ghi người đề xuất, người chốt, người đổi và căn cứ giao việc.
- Cho phép duyệt nhiều yêu cầu hoặc cả lô một lượt. Ghi nguồn bất biến trỏ về yêu cầu kèm mã băm khi duyệt. Với việc cũ, 028 chỉ bổ sung nguồn còn thiếu. Chia lại việc vẫn theo quy tắc 3/3, chờ M01. Phạm vi đọc và cách điền lô còn chờ xác nhận.

<a id="nhom-chung"></a>
### OQ-61 · Phạm vi tiếp nhận và liên kết

1. **B1.** Chỉ đưa vào hàng phân loại tin gọi bot bằng lệnh, nhắc tên hoặc trả lời bot. Theo thiết kế nhóm chung, mọi thành viên Team Tech có thể gửi tin gọi bot. Mục vào hàng chờ chưa gán dự án, chỉ chọn dự án khi phân loại. Không lưu nội dung tin, tên tệp hay nhãn người gửi. Kênh này vẫn tắt theo M03.
2. **B2.** Sau khi gán, mọi thành viên Tech thấy tên dự án của mục. Chỉ người có quyền tại dự án xem được nội dung yêu cầu, quyết định và công việc.
3. **B3.** Tại nhóm gắn dự án, thành viên Team Tech hoặc điều phối của dự án đó được lập yêu cầu việc từ tin đã xác nhận.
4. **B4.** Một tin nối được nhiều việc trong cùng dự án. Một mục của nhóm chung chỉ thuộc một dự án.
5. **B5.** Tách báo cáo số đếm theo miền sang đợt riêng.

Giữ nhóm chung tắt theo M03. Trước khi xét lại, kiểm EV-12 và EV-13 về nơi lưu nội dung, quyền nhận và phạm vi kênh. Nếu gateway tự lưu nội dung nhóm ở nơi khác, dừng và báo Chairman.

<a id="nhap-lo"></a>
### OQ-62 · Nhập lô và bảo vệ dữ liệu

- Người triển khai bật tính năng khi triển khai. Xét quyền theo từng dòng. Thành viên Team Tech hoặc điều phối dự án đích được nhập. BoM Tech ngoài danh sách Team Tech nếu là điều phối của ít nhất một dự án cũng được nhập dòng sang dự án khác thành yêu cầu chờ duyệt. Người duyệt phải khác người tạo. Xem Q-GV7-6. Dòng ngoài quyền tạo việc chuyển sang đối chiếu riêng. PM chọn nguồn ở bước xem trước. Lô ghi tên tệp, mã băm và thời điểm.
- Giữ mã, tham chiếu, trạng thái, hạn và bằng chứng trong phạm vi cho phép. Gắn cờ ô trống. Kể cả dòng ghi hoàn thành hay tạm dừng vẫn vào hàng chờ duyệt theo quy tắc tháng 11, chờ M01. Trạng thái nguồn không thay cho nghiệm thu.
- Trong cùng bảng và trang, dùng STT, mã việc và mã băm nội dung để chống lặp. Số dòng chỉ để tham chiếu. Khóa STT theo nguồn và trang, khóa mã và nội dung theo người nhập. Với dòng ngoài quyền đọc, chỉ báo STT đã nhập. Cơ chế này chưa bảo đảm loại hết trùng lặp khi STT thay đổi giữa các lượt nhập của những người không có quyền đọc dòng của nhau.
- Tách mã chính và mã tham chiếu. Tìm mã trong tiêu đề rồi mới xét ghi chú nếu được phép. **Riêng dòng thuộc miền hạn chế**, chỉ lấy mã từ tiêu đề, giữ tiêu đề, người phụ trách, người phối hợp, trạng thái và hạn. Không lưu ghi chú hay nội dung bằng chứng của dòng này. Đã chọn che ghi chú cũ của miền hạn chế ở Z2, giao thực hiện ở đợt sau. Xem Q-GV5D-2 về cách áp dụng.

### Các câu hỏi kèm theo

Các mã dưới đây giữ những điểm cần đối chiếu sau khi triển khai từng phần. Kiểm theo [§5 của sổ v0.1](SO-YEU-CAU-THIET-KE.md#cau-mo) trước khi thay đổi quy trình.

| Mã | Phạm vi cần xác nhận | Dòng cũ |
|---|---|---|
| Q-GV7-1 | Đổi người được đề xuất khi duyệt lần đầu, kể cả giữa các thành viên BoM, có phải là chia lại việc cần 3/3? Tạm tính là giao lần đầu. Đối chiếu M01. | 1243–1249 |
| Q-GV7-2 | Khi người nhận việc chưa có hoặc đã mất tư cách thành viên dự án, họ còn được đọc đến đâu trong thời gian giữ việc? Tạm thời, người thuộc Team Tech hoặc BoM Tech đã được cấp quyền theo việc được đọc cả dự án với vai `viewer` khi còn giữ việc tương ứng hoặc phần việc theo phiếu 3/3 đã áp gần nhất. Gỡ tư cách thành viên dự án không tự chấm dứt quyền đã cấp theo việc. Khi không còn dòng cấp nào đủ điều kiện, quyền này chấm dứt, lịch sử cấp vẫn còn. Phạm vi này chờ xác nhận. | 1250–1259 |
| Q-GV7-3 | Có giữ cách duyệt lô chỉ điền ô trống, muốn đổi người đã đề xuất thì duyệt riêng từng dòng? | 1260–1262 |
| Q-GV7-4 | BoM Tech xem yêu cầu của mọi dự án. Quyền này có mở rộng sang việc của mọi dự án không? Hiện mỗi giao dịch duyệt chỉ mở dự án của yêu cầu. Đối chiếu M01. | 1263–1270 |
| Q-GV7-5 | Kiểm nguồn đã có trước 028 và dấu vết thay đổi danh sách BoM. Khi người duyệt còn quyền và gửi lại cùng yêu cầu duyệt lô với cùng mã thao tác, mỗi dòng đã ghi kết quả sẽ trả lại kết quả đã lưu, kể cả khi dịch vụ hoặc nhân sự dự án thay đổi giữa hai lượt. Dòng chưa ghi được kết quả ở lượt trước sẽ được xét lại theo dữ liệu hiện tại. | 1271–1275 |
| Q-GV7-6 | Tạm thời, BoM Tech ngoài danh sách Team Tech vẫn được gửi yêu cầu. Phân loại tin hiện vẫn cần có tên trong danh sách Team Tech. Người ngoài danh sách chỉ mở được màn hình nhập bảng nếu là điều phối của ít nhất một dự án. Quyền ghi từng dòng theo [OQ-62](#nhap-lo). Còn hai điểm chờ xác nhận riêng. BoM Tech ngoài danh sách có được phân loại tin không? Nếu không điều phối dự án nào, họ có được mở màn hình nhập không? | 1276–1286 |
| Q-GV5D-1 | Có trả lời trong nhóm khi tin gọi bot bị từ chối lúc tiếp nhận? Tạm thời không trả lời trong nhóm. | 1287–1294 |
| Q-GV5D-2 | Có giữ cách che ghi chú hạn chế cũ ở Z2, chỉ người vận hành đọc được và đổi miền không tự hiện lại? | 1295–1298 |
| Q-GV5E-1 | Có giữ quyền gỡ cho người tạo liên kết hoặc một ghế BoM dự án? Phải đọc được liên kết, chọn lý do có sẵn và ở nhóm chung còn phải thuộc Team Tech. Đối chiếu M01. | 1299–1301 |
| Q-GV5E-2 | Có cho nối lại đúng cặp đã gỡ? Hiện khóa duy nhất chặn nối lại. Một lần gỡ thành công chưa đủ để chốt cả hai câu hỏi. | 1302–1304 |
| Q-GV5F-1 | Bộ chiếu GO LIVE theo lịch dùng quyền vận hành, được bàn giao ở trạng thái tắt và chờ Chairman duyệt mới bật. Chạy tay trước khung nhắc buổi sáng hoặc tách quyền cho tác nhân riêng là các lựa chọn còn chờ quyết định. | 1305–1312 |
| Q-GV5F-2 | Có cho dời buổi họp sang ngày khác? Trên web hiện chỉ đổi giờ. | 1313–1314 |
| Q-GV5F-3 | Có bỏ qua ngày nghỉ lễ? Lịch hiện tính cả ngày lễ từ thứ Hai tới thứ Sáu. | 1315–1316 |
| Q-GV5F-4 | Có giữ cách tính tạm theo từng người trong từng dự án? Đã gửi khi người đó từng gửi ít nhất một yêu cầu việc trong dự án, bất kể thời điểm và kết quả. Thiếu bằng chứng khi việc đang mở được giao cho người đó chưa có bằng chứng ở bản sửa hiện tại. Không ai thiếu thì không gửi. | 1317–1321 |
| Q-GV5F-5 | Tạm bỏ tin chưa gửi được sau 6 giờ. Chỉ xếp tin GO LIVE trong 3 giờ kể từ giờ nhắc của đích, bỏ nếu trạng thái khác ngày hoặc tin đã chờ quá 60 phút. Tin họp chỉ xếp và gửi trong khung 07:00–21:00. Bỏ tin đến lượt gửi ngoài khung, khi họp đã bắt đầu, giờ họp đã đổi, lịch đang chờ trả lời hoặc câu hỏi đã được trả lời. Nếu tin đã bỏ vẫn còn đến hạn, lượt chạy sau có thể xếp lại. Mỗi tin được xếp tối đa ba lượt, tính cả lượt đầu. Các mốc này còn chờ chốt. | 1322–1325 |
| Q-GV5F-6 | Có cho nhóm chung nhận nhắc việc? Tạm từ chối nhóm chung vì tin nêu tên dự án và tên người. Chỉ nhóm phục vụ duy nhất dự án của đích mới đủ điều kiện nhận. Theo M04, tách lịch nhóm khỏi lịch nhắc riêng và kiểm biên nhận từng lượt. | 1326–1328 |
| Q-GV5F-7 | Những ai thuộc danh sách GO LIVE của từng dự án? Tạm xét mọi thành viên Team Tech, kể cả người không làm dự án đó, nhưng chỉ đếm việc trong chính dự án. Danh sách được xét không xác nhận lịch đã bật. Còn chờ chọn giữa cách này, chỉ người thuộc dự án hoặc được giao việc, và danh sách riêng cho mỗi đích. | 1329–1334 |

## Cài đặt, quan sát và sao lưu

Các mục từ 28/11 đến 18/12 ghi tiêu chí cần kiểm ở từng môi trường. Xem VH-01 đến VH-07 và M02 để đối chiếu mã nguồn với bằng chứng vận hành.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-63"></a>**OQ-63** | Thứ tự nạp | Kiểm phạm vi tìm plugin, quyền đọc thực tế và bản được chọn khi trùng. Dừng nếu không xác định được phạm vi quét hoặc tên plugin. Khi phát hiện trùng khóa plugin, dừng dù đã xác định được bản sẽ nạp hay chưa. Ghi rõ kết quả đối chiếu thứ tự nạp. Còn phải đối chiếu phạm vi quét với phiên bản thực chạy. | 1339–1342 |
| <a id="oq-64"></a>**OQ-64** | Thông tin bản phát hành | Chốt nguồn, định dạng và vị trí siêu dữ liệu. Đối chiếu phiên bản và mã băm với gói đã duyệt. | 1343–1346 |
| <a id="oq-65"></a>**OQ-65** | Danh tính thực thi | Xác minh người chạy và loại dịch vụ trước khi cài. Kiểm quyền bằng đúng danh tính thực thi. Dừng nếu không xác minh được danh tính hoặc phạm vi dịch vụ. Tạm chặn dịch vụ hệ thống thiếu người chạy hoặc chạy với quyền cao nhất, dịch vụ người dùng tự khai người hay nhóm chạy và dịch vụ trùng tên ở cả hai phạm vi. Cần xác nhận phạm vi thực tế. | 1347–1353 |
| <a id="oq-66"></a>**OQ-66** | Xem trạng thái | Thiết kế V2 tạm chỉ cho quản trị tài khoản hoặc BoM Tech xem trạng thái, áp dụng cùng quy tắc trên giao diện và API. Các vai khác bị từ chối. Chờ xác nhận vai được phép xem sau thay đổi ở M01. | 1358–1361 |
| <a id="oq-67"></a>**OQ-67** | Kết nối gateway | Kiểm riêng từng gateway và từng tập hồ sơ trước, sau thay đổi và khi quay lui. Chỉ báo đủ khi từng tập đều đủ. Thiết kế V2 yêu cầu bằng chứng về số hồ sơ kết nối có tuổi dưới 15 phút. Thiếu bằng chứng đủ mới thì hiện “chưa đo”, kể cả khi tiến trình đang chạy. | 1362–1365 |
| <a id="oq-68"></a>**OQ-68** | Phiên bản đang nạp | Đối chiếu bằng chứng của tiến trình đang chạy với lần khởi động hiện tại. Khi bản trên đĩa đổi, kiểm riêng bản đang nạp và loại biên nhận của tiến trình cũ. Thiết kế V2 yêu cầu bằng chứng của từng hồ sơ do tiến trình tạo, có tuổi dưới 15 phút tính từ lúc quan sát. Chỉ có bản trên đĩa, thiếu bản kỳ vọng hoặc thiếu bằng chứng đủ mới thì hiện “chưa đo”. Bản nạp khác bản kỳ vọng phải báo lệch dù bản trên đĩa khớp. | 1366–1369 |
| <a id="oq-69"></a>**OQ-69** | Bản sao lược đồ cũ | Tạm phục hồi theo lược đồ tương ứng rồi kiểm nâng cấp trên bản sao. Cần xác minh đủ bảng và cơ chế kiểm soát sau chuyển đổi. | 1370–1372 |
| <a id="oq-70"></a>**OQ-70** | Quyền quan sát | Kiểm phạm vi tổ chức và quyền tối thiểu ở cơ sở dữ liệu. Cách áp dụng tạm giả định cụm chỉ phục vụ một tenant. Kiểm tra hiện tại chưa loại trừ mọi quyền kế thừa ngoài phạm vi ứng dụng trên cụm dùng chung. Việc ràng buộc danh tính với tenant và kiểm các vai ngoài phạm vi còn chờ xử lý. Cần bằng chứng cả trường hợp được phép và bị từ chối. | 1373–1378 |
| <a id="oq-71"></a>**OQ-71** | Độ mới của số đo | Khi môi trường đổi, kiểm lại cách ghi thời điểm khởi động, chế độ chạy plugin và thứ tự nâng cấp. Theo tiêu chí V3, với biên nhận gắn mã tiến trình (PID), hiện “chưa đo” nếu chưa xác minh được PID của gateway đang chạy, PID không khớp, thiếu cả hai căn cứ khởi động hoặc có bất kỳ căn cứ nào không khớp. Nếu cả hai nguồn có dấu nhận diện lần khởi động, hai dấu phải khớp. Nếu có giờ dịch vụ bắt đầu, thời điểm quan sát không được sớm hơn giờ đó. Biên nhận không gắn PID được xét theo ngưỡng độ mới. Riêng khi quan sát gateway qua tệp trạng thái, thiếu PID đã xác minh thì hiện “chưa đo”. Cũng hiện “chưa đo” nếu chưa đối chiếu được tiến trình con hoặc số đo quá ngưỡng áp dụng. Với cầu nối 0.3.7, nâng web lên 0.9.8 trước để nhận số đếm hàng gửi. Thiếu số đếm thì không ghi kết quả, không suy thành 0. Chưa có bản sao lưu kèm SHA-256 thì mục sao lưu vẫn là “chưa đo”. | 1383–1391 |
| <a id="oq-72"></a>**OQ-72** | Sao lưu ngoài máy (off-host) | **Tạm dừng, chưa bật.** Giữ sao lưu cục bộ theo V4. Theo Q35, bỏ lớp mã hóa age cho bản V4 ngoài máy. Xem VH-07. Chỉ áp dụng cho đích và phạm vi kiểm soát đã được phê chuẩn, đủ điều kiện bảo vệ kho. Thay đổi đích hoặc phạm vi phải trình duyệt lại. Chỉ xem xét bật riêng sau khi sửa VH-06, kiểm độc lập và được phê duyệt. | 1396–1400 |

### Điều kiện nghiệm thu ngoài máy

Cần hai lượt kéo tự động liên tiếp đúng hạn trên hai bản sao khác nhau. Mỗi lượt có biên nhận khớp SHA-256. Một lượt diễn tập trên PostgreSQL 16 phải có biên nhận khớp SHA-256, khớp 81 bảng và còn 0 cơ sở dữ liệu tạm. Kiểm cả trạng thái đạt và lỗi trên màn hình vận hành. Cần đối chiếu, kiểm độc lập rồi trình Chủ tịch chốt. Bằng chứng phục hồi cục bộ chỉ áp dụng cho bản cục bộ.

## Tra biên bản cũ

Dòng 1–39 tóm tắt 21 câu hỏi đầu. Những phần bổ sung có thể thay đổi cách đọc một mục trước đó.

| Dòng cũ | Nội dung cần đọc cùng |
|---|---|
| 841–854 | [Phiếu đổi quyền](#oq-29), quy tắc S13 và Q10. |
| 855–871 | [Quyền đọc nháp](#oq-45) và [mốc đầu vào](#oq-46). |
| 924–996 | [Phiên bản nguồn](#oq-53) đến [miền chưa xác định](#oq-56). |
| 1046–1071 | [Thứ tự tin](#oq-58) và điều kiện kiểm trước khi bật AI. |
| 1084–1109 | [Phục hồi luồng](#oq-59), N2 cần biên nhận thử lại hoặc mất tin khi gặp lỗi khóa. Đo từ lúc lấy tới lúc thả khóa 023 để kiểm ngưỡng dưới 500 ms, tách khỏi thời gian toàn lệnh. Xem [§5, N2 và khóa 023](SO-YEU-CAU-THIET-KE.md#cau-mo). |
| 1110–1142, 1220–1242 | [Giao việc](#oq-60), [nhóm chung](#oq-61), [nhập lô](#oq-62) và các câu hỏi kèm theo. |
| 1335–1338, 1354–1357, 1379–1382, 1392–1395 | Mở đầu bốn phần về [kiểm trước cài](#oq-63), [trạng thái](#oq-66), [nguồn số đo](#oq-71) và [sao lưu](#oq-72). |

Khi cập nhật, giữ mã OQ, ghi ngày, phân biệt quyết định với cách triển khai và dẫn đến bằng chứng phù hợp phạm vi công khai. Giữ nguyên lịch sử xác nhận trong hồ sơ nội bộ.
