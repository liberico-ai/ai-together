# AI Together · Sổ câu hỏi và quyết định thiết kế

Bản công khai ngày 19/12/2026. Tra theo mã OQ để biết hướng đã chọn, giới hạn áp dụng và việc còn phải kiểm chứng. [Sổ yêu cầu và thiết kế v0.1](SO-YEU-CAU-THIET-KE.md) ghi tình trạng từng tính năng ở §2, quyết định theo ngày ở §4 và các điểm chưa thống nhất ở §5.

**Quyền duyệt đang được rà lại.** Chỉ đạo ngày 18/12 bỏ vai BoM Tech khỏi các bước duyệt. Phạm vi và người thay thế còn chờ chốt tại M01. Các quy tắc biểu quyết tháng 11 dưới đây chỉ ghi lịch sử thiết kế. Không dùng chúng để cấp quyền.

**Cách tra cứu.** OQ là câu hỏi thiết kế, Q là quyết định trong sổ v0.1, M là điểm cần đối chiếu. Một hướng đã chọn vẫn có thể cần nghiệm thu. Cột dòng cũ giúp tra các biên bản trước khi rút gọn theo bản lưu 1.400 dòng ngày 19/12. Khi trích dẫn mới, dùng mã và liên kết đến mục, ví dụ [OQ-29](#oq-29).

## Dự án, tài liệu và tiếp nhận

Ngày 12/11 thống nhất hướng cho 21 câu hỏi đầu tiên. ADR-002 bản 1.1 đã được ký cùng ngày. Phân biệt phê duyệt thiết kế với xác nhận dữ liệu thực tế.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-01"></a>**OQ-01** | Căn cứ cho sổ dự án | Dùng ADR-002 bản 1.1 đã ký làm căn cứ cho thay đổi lược đồ. Trạng thái dự thảo trước khi ký đã hết hiệu lực. | 40–48 |
| <a id="oq-02"></a>**OQ-02** | Phạm vi ADR | Bao gồm sổ dự án, kênh, sự kiện nguồn, tiếp nhận và hàng gửi. Quyền ghi sự kiện bắt đầu ở giai đoạn tiếp nhận. | 49–57 |
| <a id="oq-03"></a>**OQ-03** | Nhãn phiên bản | Lấy số phiên bản từ một nguồn. Phân biệt mức xác minh và chỉ ghi đã kiểm thực tế khi đủ bằng chứng theo [OQ-23](#oq-23). | 58–66 |
| <a id="oq-04"></a>**OQ-04** | Miền báo cáo | Tách miền báo cáo khỏi tổ chức và quyền dự án. Người có thẩm quyền xác nhận ánh xạ có nguồn. AI không đề xuất hay tự gán. Chưa xác nhận thì tách khỏi tổng của từng miền. | 67–75 |
| <a id="oq-05"></a>**OQ-05** | Nháp và bản chuẩn | Dùng hai con trỏ riêng. Khi chưa có bản được duyệt, hiện “Chưa có”. Giữ trạng thái chờ nếu thiếu nguồn gốc. | 76–84 |
| <a id="oq-06"></a>**OQ-06** | Việc chưa đối soát | Giữ tham chiếu nguồn và nhãn chưa đối soát. Người quản lý dự án xác nhận ánh xạ trước khi cấp mã việc. | 85–93 |
| <a id="oq-07"></a>**OQ-07** | Lưu bản chụp | Ban đầu chỉ lập chỉ mục và ghi mức xác minh mã băm. Trước khi đóng băng, tải lên, duyệt hay công bố bản chuẩn thật, chốt quyền nguồn, thời hạn lưu và thử khôi phục kho tài liệu thành công. | 94–102 |
| <a id="oq-08"></a>**OQ-08** | Quyền của bot | Tách quyền tra cứu chỉ đọc khỏi quyền tiếp nhận giới hạn. Kiểm riêng quyền cho từng thao tác ghi. | 103–111 |
| <a id="oq-09"></a>**OQ-09** | Hai đường nhận tin | Sổ ticket tiếp tục quản lý trạng thái ticket. Cần chứng minh cùng một tin đến cả inbox và hệ thống ticket, rồi đối chiếu thành công hai bản kê. Nếu thiếu bằng chứng, giữ quy trình hiện có. | 112–120 |
| <a id="oq-10"></a>**OQ-10** | Tin có tệp | Tiếp nhận qua tuyến riêng có xác thực. Truyền con trỏ và mã băm của tệp. Kiểm loại và kích thước theo giới hạn đã duyệt. | 121–129 |
| <a id="oq-11"></a>**OQ-11** | Gửi phản hồi | Gateway lấy tin từ hàng gửi và trả biên nhận. Kiểm đúng nhóm, chủ đề và quyền nhận trước khi kích hoạt từng kênh. | 130–138 |
| <a id="oq-12"></a>**OQ-12** | Kiểm luồng tài khoản | Kiểm riêng tin nhắn trực tiếp có biên nhận, phiếu đổi quyền và ca hai người thực sự biểu quyết. Xem M01 khi áp dụng. | 139–147 |
| <a id="oq-13"></a>**OQ-13** | Bộ ca quản lý dự án | Giữ tám ca PM riêng với các ca tiếp nhận thật. Phạm vi ban đầu gồm XI-01, XI-07 và XI-08. Hoãn XI-02 đến XI-06. | 148–156 |
| <a id="oq-14"></a>**OQ-14** | Kỹ năng AI | Thử sáu kỹ năng bằng đầu ra giả lập. Trước khi bật Z4 cần danh tính thực thi riêng, kiểm quyền, phân loại dữ liệu cho từng mô hình và phê duyệt riêng. | 157–165 |
| <a id="oq-15"></a>**OQ-15** | Nghiệm thu công việc | Giữ ca hồi quy chia lại việc 3/3 theo thiết kế cũ. Phân biệt đóng ticket, chấp nhận kỹ thuật và nghiệm thu nghiệp vụ. Phạm vi bằng chứng khác chờ quyết định riêng. | 166–174 |
| <a id="oq-16"></a>**OQ-16** | Phụ thuộc tài liệu | Trước hết lưu liên kết và đánh dấu cần xem lại. Sau đó mới truy tác động và thông báo. Mỗi bước giữ quyền đọc của dự án. | 175–183 |
| <a id="oq-17"></a>**OQ-17** | Đánh giá cá nhân | Hiển thị công việc và độ phủ bằng chứng. Điểm nháp chỉ dùng tham khảo. Cần chốt cách tính, người được xem và mục đích trước khi sử dụng chính thức. | 184–192 |
| <a id="oq-18"></a>**OQ-18** | Quản lý sự cố | Soạn và duyệt SPEC-010 cùng ADR-003 trước khi phát triển sau đợt thử. Đối chiếu phạm vi thực tế theo CV-09. | 193–201 |
| <a id="oq-19"></a>**OQ-19** | Phiên bản đang chạy | Thông tin dịch vụ tự khai chỉ dùng báo cáo. Chốt danh mục dịch vụ và nguồn quan sát độc lập để xác nhận bản thực sự chạy. | 202–210 |
| <a id="oq-20"></a>**OQ-20** | Quay lui lược đồ | Từ thay đổi 013, đặt kịch bản quay lui ngoài đường chạy tự động và thử trên bản sao. Dữ liệu thật cần phê duyệt riêng. | 211–219 |
| <a id="oq-21"></a>**OQ-21** | Bộ mẫu tài liệu | Quản lý T0–T6 theo phiên bản và mã băm. Hệ thống giữ chỉ mục. Cài kỹ năng cho bot là bước riêng. | 220–232 |

## Nguồn, quyền đọc và phạm vi dự án

Các quyết định 12–14/11 tương ứng với nền tảng tra cứu và tiếp nhận. Đối chiếu Q01–Q04 và Q10 khi kiểm quyền.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-22"></a>**OQ-22** | Cập nhật chỉ mục | Chỉ tác nhân vận hành được phép tạo lại chỉ mục. Tách quyền này khỏi quyền dùng ứng dụng. | 233–242 |
| <a id="oq-23"></a>**OQ-23** | Bằng chứng cầu nối | Giữ nhãn chưa xác minh tới khi có bằng chứng độc lập từ đường nhận thật. Kiểm riêng biên nhận gửi và kết quả nghiệp vụ. | 243–252 |
| <a id="oq-24"></a>**OQ-24** | Mã thao tác tài liệu | Từ chối dùng lại cùng mã thao tác cho dự án khác. Kiểm cả trường hợp gửi lại đúng yêu cầu ban đầu. | 253–262 |
| <a id="oq-25"></a>**OQ-25** | Liên kết nguồn | Chỉ nhận địa chỉ thuộc danh sách cho phép của từng loại nguồn. Kiểm riêng cấu hình và bằng chứng truy cập thực tế. | 263–278 |
| <a id="oq-26"></a>**OQ-26** | Đối soát ticket | Thử bằng dữ liệu giả lập. Khi đối soát thật, mỗi bên xuất bản kê riêng. Không tự nhập trạng thái từ sổ khác. | 279–289 |
| <a id="oq-27"></a>**OQ-27** | Kênh nhiều dự án | Đường tiếp nhận trực tiếp đòi hỏi một dự án xác định. Từ chối khi mơ hồ. Đường phân loại nhóm chung xem [OQ-61](#oq-61). | 290–301 |
| <a id="oq-28"></a>**OQ-28** | Lưu trích đoạn | Theo cách áp dụng đang chờ xác nhận, mặc định giữ con trỏ và mã băm. Chỉ giữ trích đoạn khi kênh cho phép rõ ràng và chính sách miền cho phép. Ưu tiên giới hạn chặt hơn. | 302–318 |
| <a id="oq-29"></a>**OQ-29** | Đổi quyền tài khoản | Q04 tách cấp lần đầu và đổi quyền. Theo S13, với phiếu đổi quyền, lá đồng ý của Chủ tịch không tính, lá từ chối của Chủ tịch đóng phiếu. Ba điểm còn chờ ở §5 là tự bỏ phiếu, thời hạn và cách tính phiếu từ chối. Xem M01. | 319–337 |
| <a id="oq-30"></a>**OQ-30** | Chính sách thay đổi | Xét chính sách tại từng lần sửa. Khi quyền bị thu hẹp, che ngay cả nội dung đã lưu. Xử lý xóa theo quy trình riêng. | 338–355 |

## Nhận xét, duyệt tài liệu và quyền xem

Các lựa chọn ngày 15–16/11 áp dụng theo dự án và loại tài liệu. Q05–Q07 ghi căn cứ phân quyền. Các phiếu cấp quyền còn chịu điều kiện M01.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-31"></a>**OQ-31** | Phân vai | Điều phối chỉ định người nhận xét. Cấp quyền duyệt bản chuẩn qua phiếu riêng. Cấm tự chỉ định và phải nêu loại tài liệu. | 356–384 |
| <a id="oq-32"></a>**OQ-32** | Kênh quyết định | Thực hiện quyết định tài liệu trên thẻ ở web. Phản hồi ngắn trên kênh trò chuyện không có hiệu lực duyệt tài liệu. | 385–407 |
| <a id="oq-33"></a>**OQ-33** | Người trình phiếu | Cho phép điều phối trình phiếu cấp quyền duyệt cho thành viên dự án mình. Lưu căn cứ và người trình. | 408–432 |
| <a id="oq-34"></a>**OQ-34** | Thu hồi quyền nhận xét | Mọi điều phối của dự án đều có thể thu hồi nếu ghi căn cứ. Giữ dấu vết cấp và thu hồi. | 433–455 |
| <a id="oq-35"></a>**OQ-35** | Xung đột vai trò | Loại người trình khỏi biểu quyết cho đề xuất của chính họ, kể cả khi họ giữ thêm vai trò duyệt. | 456–494 |
| <a id="oq-36"></a>**OQ-36** | Rút và hủy | Người trình rút phiếu của mình. Quản trị tài khoản có thao tác hủy riêng. Cả hai ghi lý do và chịu giới hạn ở các mục 48–52. | 495–512 |
| <a id="oq-37"></a>**OQ-37** | Người trình mất vai | Phiếu vẫn có thể được áp dụng. Hiển thị rõ việc thay đổi vai của người trình để người quyết định biết. | 513–529 |
| <a id="oq-38"></a>**OQ-38** | Trình cho điều phối khác | Cho phép đề xuất một điều phối khác trong cùng dự án. Phiếu phải thể hiện vai trò liên quan. | 530–553 |
| <a id="oq-39"></a>**OQ-39** | Người chỉ định mất vai | Quyền nhận xét đã cấp tiếp tục có hiệu lực. Cảnh báo cho điều phối đang quản lý dự án. | 554–570 |
| <a id="oq-40"></a>**OQ-40** | Người nhận xét mất quyền đọc | Đánh dấu và tạm ngưng quyền nhận xét tới khi người đó có lại quyền đọc. Vẫn tôn trọng quyết định thu hồi. | 571–587 |
| <a id="oq-41"></a>**OQ-41** | Xem căn cứ ủy quyền | Điều phối xem đầy đủ. Người được chỉ định xem căn cứ của mình. Người đọc khác chỉ thấy phân công theo loại tài liệu. | 588–604 |
| <a id="oq-42"></a>**OQ-42** | Một người nhiều tài khoản | Kiểm soát danh tính khi cấp tài khoản. Phân biệt kiểm tra trùng tài khoản với xác minh cùng một người. | 605–624 |
| <a id="oq-43"></a>**OQ-43** | Xem cảnh báo | Chỉ điều phối thấy cảnh báo người chỉ định đã mất vai. Giữ riêng quyền xem căn cứ của đương sự. | 625–640 |
| <a id="oq-44"></a>**OQ-44** | Danh sách người duyệt | Người có quyền đọc dự án được xem ai duyệt loại tài liệu nào trong dự án đó. | 641–660 |

## Độ tin cậy của nháp và trạng thái phiếu

Quyết định về phiếu ngày 16/11 và về nháp ngày 18/11 bổ sung cho các câu hỏi ban đầu. Xem Q08–Q11.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-45"></a>**OQ-45** | Đọc nháp AI | Xét lại quyền trên nguồn mỗi lần đọc. Chỉ người có quyền xác nhận mới được xem nội dung tương ứng. Chặn ghi nháp khi miền chỉ cho phép tham chiếu. | 661–676 |
| <a id="oq-46"></a>**OQ-46** | Đầu vào đã đổi | Giữ nháp để rà lại nếu tài liệu có bản mới hoặc luồng có tin hay bản sửa mới hơn mốc nháp đã dùng. Chặn xác nhận trong thời gian này. | 677–688 |
| <a id="oq-47"></a>**OQ-47** | Thứ tự phiếu | Ưu tiên phiếu còn biểu quyết được, mới tạo trước. Phiếu đã đóng xếp theo giờ đóng, mới nhất trước. Nhóm triển khai dùng giờ hết hạn cho phiếu quá hạn chưa đóng. Lấy 30 phiếu sau khi xếp. | 689–719 |
| <a id="oq-48"></a>**OQ-48** | Trình lại | Tự rút thì được trình lại ngay trong hạn mức. Sau khi bị hủy hoặc từ chối, tính khoảng chờ của cùng cặp người từ lúc phiếu đóng. | 720–757 |
| <a id="oq-49"></a>**OQ-49** | Phạm vi hủy | Thao tác hủy riêng của quản trị tài khoản chỉ áp dụng cho phiếu do điều phối trình theo quy trình này. | 758–777 |
| <a id="oq-50"></a>**OQ-50** | Người trình đổi vai | Người trình còn là thành viên dự án có thể xem và rút phiếu đủ điều kiện. Khi họ đã rời dự án, chuyển việc hủy cho quản trị tài khoản. | 778–801 |
| <a id="oq-51"></a>**OQ-51** | Đã có người đồng ý | Người trình chỉ tự rút khi chưa có ai đồng ý. Người có quyền hủy xử lý riêng các phiếu còn mở theo [OQ-49](#oq-49). | 802–822 |
| <a id="oq-52"></a>**OQ-52** | Theo dõi phiếu | Cho người trình phân biệt giai đoạn chờ biểu quyết với giai đoạn đủ phiếu nhưng còn chờ áp dụng. | 823–840 |

## Nguồn của nháp và phục hồi luồng tin

Các hướng ngày 19–22/11 đặt điều kiện trước khi bật AI. Xem Q13–Q15 và Q18. Việc có mã xử lý từng trường hợp vẫn cần kiểm chứng bằng đúng vai.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-53"></a>**OQ-53** | Mốc đối chiếu | Kiểm từng bản sửa được trích và thứ tự sự kiện trong luồng. Khi nguồn đã có phiên bản mà nháp thiếu mốc, giữ lại để đối chiếu. | 872–883 |
| <a id="oq-54"></a>**OQ-54** | Miền bị siết quyền | Che nội dung không còn được phép xem. Việc loại bỏ nội dung đã lưu cần quy trình được duyệt, giữ định danh và bằng chứng đối chiếu. | 884–898 |
| <a id="oq-55"></a>**OQ-55** | Tin thiếu dẫn nguồn | Che và chặn xác nhận nháp ứng viên nếu luồng có nội dung bị hạn chế, kể cả khi thiếu trích dẫn. Tách nội dung tin khỏi đầu vào soạn nháp tài liệu. | 899–913 |
| <a id="oq-56"></a>**OQ-56** | Chưa xác định miền | Hướng đã chọn là chặn ghi, che khi đọc và giữ nháp khi xác nhận. Kiểm cùng thiết kế danh tính AI trước khi bật. | 914–923 |
| <a id="oq-57"></a>**OQ-57** | Hồ sơ phát hành | Chỉ dùng nội dung bản chuẩn. Ghi thêm con trỏ tới bản mới nhất nếu khác. Bản mới hơn chưa duyệt cũng làm nháp cũ cần được xem lại. | 997–1033 |
| <a id="oq-58"></a>**OQ-58** | Trả lời đến trước | Khi tin gốc chưa ghi xong, giữ luồng riêng đã xác lập lúc nhận câu trả lời. Kiểm lại thứ tự bằng dữ liệu từ hệ thống. | 1034–1045 |
| <a id="oq-59"></a>**OQ-59** | Luồng thiếu số | Phục hồi phải bảo toàn trạng thái giữ. Cần quy trình đánh số có thẩm quyền, bằng chứng đối soát và thử lại trước khi cho phép xác nhận. | 1072–1083 |

## Từ yêu cầu đến công việc

Hướng ngày 25–26/11 phân biệt tiếp nhận, phân loại, duyệt và giao việc. Một biên nhận tin chỉ xác nhận bước tiếp nhận. Xem Q19–Q23 và M01. Hướng duyệt lô đã được chọn. Cách điền ô trống và phạm vi đọc ngoài dự án còn chờ xác nhận.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-60"></a>**OQ-60** | Giao việc lần đầu | Thành viên Tech có thể gửi yêu cầu ở mọi dự án. Lưu riêng người đề xuất, người chốt và người thực hiện. Tách người tạo khỏi người duyệt, người làm khỏi người nghiệm thu. Chia lại việc là quy trình riêng. | 1143–1173 |
| <a id="oq-61"></a>**OQ-61** | Nhóm chung | Giữ tiếp nhận nhóm chung tắt theo M03. Muốn đổi cần xác minh nơi lưu nội dung, quyền nhận và phạm vi kênh. Khi gỡ liên kết sai, chỉ gỡ đúng cặp và ghi lý do. | 1174–1189 |
| <a id="oq-62"></a>**OQ-62** | Nhập hàng loạt | Xem trước và xác nhận nguồn. Kiểm trùng, phân biệt mã chính với mã tham chiếu và tôn trọng giới hạn dữ liệu theo miền. Giữ nguyên bảng nguồn. Trạng thái nguồn không thay cho nghiệm thu. | 1190–1219 |

### Các câu hỏi kèm theo

Các mã dưới đây giữ những điểm cần đối chiếu sau khi triển khai từng phần. Kiểm theo §5 của sổ v0.1 trước khi thay đổi quy trình.

| Mã | Phạm vi cần xác nhận | Dòng cũ |
|---|---|---|
| Q-GV7-1, Q-GV7-2, Q-GV7-3 | Thay đề xuất lúc duyệt, quyền đọc ngoài dự án và cách xử lý ô trống khi duyệt lô. | 1243–1262 |
| Q-GV7-4, Q-GV7-5, Q-GV7-6 | Phạm vi duyệt, điều kiện vận hành và trường hợp biên khi nhập lại. | 1263–1286 |
| Q-GV5D-1, Q-GV5D-2 | Phản hồi khi từ chối tiếp nhận và cách che ghi chú hạn chế. | 1287–1298 |
| Q-GV5E-1, Q-GV5E-2 | Quyền gỡ và điều kiện nối lại cùng cặp. Một ca gỡ thành công chưa đủ để kết luận cả hai. | 1299–1304 |
| Q-GV5F-1, Q-GV5F-2, Q-GV5F-3 | Quyền tạo báo cáo, dời giờ hay dời ngày và xử lý ngày nghỉ. | 1305–1316 |
| Q-GV5F-4, Q-GV5F-5, Q-GV5F-6, Q-GV5F-7 | Cách xác định việc còn thiếu, thời hạn tin, đích nhận và danh sách dự án. Theo M04, tách lịch nhóm khỏi lịch nhắc riêng và đối chiếu biên nhận từng lượt. | 1317–1334 |

## Cài đặt, quan sát và sao lưu

Các mục từ 28/11 đến 18/12 ghi tiêu chí cần kiểm ở từng môi trường. Xem VH-01 đến VH-07 và M02 để đối chiếu mã nguồn với bằng chứng vận hành.

| Mã | Vấn đề | Hướng xử lý và điều kiện | Dòng cũ |
|---|---|---|---|
| <a id="oq-63"></a>**OQ-63** | Thứ tự nạp | Kiểm phạm vi tìm plugin, quyền đọc thực tế và bản được chọn khi trùng. Dừng khi không xác định được phạm vi. | 1339–1342 |
| <a id="oq-64"></a>**OQ-64** | Thông tin bản phát hành | Chốt nguồn, định dạng và vị trí siêu dữ liệu. Đối chiếu phiên bản và mã băm với gói đã duyệt. | 1343–1346 |
| <a id="oq-65"></a>**OQ-65** | Danh tính thực thi | Xác minh người chạy và loại dịch vụ trước khi cài. Kiểm quyền bằng đúng danh tính thực thi. | 1347–1353 |
| <a id="oq-66"></a>**OQ-66** | Xem trạng thái | Đối chiếu cùng một quy tắc quyền trên giao diện và API. Chờ xác nhận vai được phép xem sau thay đổi ở M01. | 1358–1361 |
| <a id="oq-67"></a>**OQ-67** | Kết nối gateway | Kiểm riêng từng gateway và từng tập hồ sơ trước, sau thay đổi và khi quay lui. Chỉ báo đủ khi từng tập đều đủ. | 1362–1365 |
| <a id="oq-68"></a>**OQ-68** | Phiên bản đang nạp | Đối chiếu bằng chứng của tiến trình đang chạy với lần khởi động hiện tại. Khi bản trên đĩa đổi, kiểm riêng bản đang nạp và loại biên nhận của tiến trình cũ. | 1366–1369 |
| <a id="oq-69"></a>**OQ-69** | Bản sao lược đồ cũ | Tạm phục hồi theo lược đồ tương ứng rồi kiểm nâng cấp trên bản sao. Cần xác minh đủ bảng và cơ chế kiểm soát sau chuyển đổi. | 1370–1372 |
| <a id="oq-70"></a>**OQ-70** | Quyền quan sát | Kiểm phạm vi tổ chức và quyền tối thiểu ở cơ sở dữ liệu. Cần bằng chứng cả trường hợp được phép và bị từ chối. | 1373–1378 |
| <a id="oq-71"></a>**OQ-71** | Độ mới của số đo | Khi môi trường đổi, kiểm lại cách ghi thời điểm khởi động, chế độ chạy plugin và thứ tự nâng cấp. Đánh dấu chưa xác minh nếu thiếu số đo. | 1383–1391 |
| <a id="oq-72"></a>**OQ-72** | Sao lưu ngoài máy (off-host) | **Tạm dừng, chưa bật.** Giữ sao lưu cục bộ theo V4. Q35 thay phương án cũ, xem VH-07. Chỉ xem xét bật riêng sau khi sửa VH-06, kiểm độc lập và được phê duyệt. | 1396–1400 |

### Điều kiện nghiệm thu ngoài máy

Cần hai lượt kéo tự động liên tiếp đúng hạn trên hai bản sao khác nhau. Mỗi lượt có biên nhận khớp SHA-256. Một lượt diễn tập trên PostgreSQL 16 phải có biên nhận khớp SHA-256, khớp 81 bảng và còn 0 cơ sở dữ liệu tạm. Kiểm cả trạng thái đạt và lỗi trên màn hình vận hành. Cần đối chiếu, kiểm độc lập rồi trình Chủ tịch chốt. Bằng chứng phục hồi cục bộ chỉ áp dụng cho bản cục bộ.

## Tra biên bản cũ

Dòng 1–39 tóm tắt 21 câu hỏi đầu. Những phần bổ sung có thể thay đổi cách đọc một mục trước đó.

| Dòng cũ | Nội dung cần đọc cùng |
|---|---|
| 841–852 | [Phiếu đổi quyền](#oq-29), quy tắc S13 và Q10. |
| 853–871 | [Quyền đọc nháp](#oq-45) và [mốc đầu vào](#oq-46). |
| 924–996 | [Phiên bản nguồn](#oq-53) đến [miền chưa xác định](#oq-56). |
| 1046–1071 | [Thứ tự tin](#oq-58) và điều kiện kiểm trước khi bật AI. |
| 1084–1109 | [Phục hồi luồng](#oq-59) và các xác nhận riêng còn chờ ở §5. |
| 1110–1142, 1220–1242 | [Giao việc](#oq-60), [nhóm chung](#oq-61), [nhập lô](#oq-62) và các câu hỏi kèm theo. |
| 1335–1338, 1354–1357, 1379–1382, 1392–1395 | Mở đầu bốn phần về [kiểm trước cài](#oq-63), [trạng thái](#oq-66), [nguồn số đo](#oq-71) và [sao lưu](#oq-72). |

Khi cập nhật, giữ mã OQ, ghi ngày, phân biệt quyết định với cách triển khai và dẫn đến bằng chứng phù hợp phạm vi công khai. Giữ nguyên lịch sử xác nhận trong hồ sơ nội bộ.
