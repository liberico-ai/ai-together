# Luật làn dev LibeTech AI OS

**Phiên bản:** 0.1. Chairman duyệt chữ ngày 27/12/2026. Có hiệu lực từ ngày tệp được gộp vào nhánh.
**Phạm vi:** mọi PR có nhánh đích `libetech-ai-os`, mở từ ngày luật được gộp vào nhánh.
**Chuẩn nền:** Quality Gate v1.0 của LibeTech. Luật này chỉ được chặt thêm. Hai bên lệch nhau thì theo điều chặt hơn.

## Vai

| Vai | Việc | Hiện là |
|---|---|---|
| Dựng | Viết mã, mở PR | Antigravity |
| Soát | Soát đề, soát PR, kết luận. Không sửa mã của PR mình soát | Codex |
| Điều phối | Giao việc, nghiệm thu, nhận tín hiệu giám sát | Cowork của làn |
| Chairman | Duyệt luật, cho ngoại lệ | |

Đổi tên ở cột «Hiện là» không phải đổi luật.

## Dòng khai

Mọi PR hiện đi qua một tài khoản GitHub, nên tên bên làm phải ghi thành chữ.

Mỗi việc có một issue. Bình luận đã đăng làm đề hoặc làm kết luận thì không sửa. Muốn đổi thì đăng bình luận mới.

**1. Bình luận đề trên issue của việc:**

```
DE-BAI:
CHAN-KHI: <loại lỗi làm PR của đề này không được gộp>
<nội dung đề, hoặc đường dẫn tới tệp đề>
```

**2. Bình luận soát đề trên cùng issue, đăng trước commit đầu tiên của PR:**

```
SOAT-DE: <bên soát> | DAT hoặc KHONG_DAT | de <liên kết tới bình luận đề>
```

**3. Mô tả PR:**

```
VIEC: #<số issue>
DE: <liên kết tới bình luận đề>
DUNG: <bên dựng>
```

**4. Bình luận trên PR, mỗi vòng soát một bình luận:**

```
SOAT: <bên soát> | vong <n> | commit <40 ký tự sha đầu PR đã soát> | DAT hoặc KHONG_DAT
```

Ai đăng hộ bên soát thì dán kèm nguyên văn kết luận của bên soát ở dưới dòng đó.

## Bảy luật

### 1. Bên dựng không tự soát

**Đạt khi:** bình luận `SOAT` mới nhất trước giờ gộp kết luận `DAT`, ghi đúng sha đầu PR lúc gộp, tên bên soát khác tên ở `DUNG`, và bình luận đó không bị sửa sau giờ gộp.
Có commit mới sau `DAT` thì phải soát lại.

### 2. Không gộp khi chưa qua cổng máy

Cổng gồm ba lệnh: `npm run typecheck`, `npm test -- --coverage`, `python3 -m unittest discover -s tests -p 'test_bot_bridge.py'`.

**Đạt khi:** đủ ba điều sau.

1. Sha đầu PR có lượt kiểm tên `kiem-ma` kết luận `success` trước giờ gộp.
2. Lượt đó có ba bước tên `typecheck`, `test`, `bridge`, cả ba kết luận `success`.
3. Trong tệp workflow đọc ở chính sha đó, `run` của mỗi bước là đúng nguyên văn một lệnh trên, không thêm gì, không khai `shell` và không có `continue-on-error`.

Khi cổng chưa dựng, bên dựng chạy ba lệnh và dán kết quả vào PR. PR đó vẫn tính là chưa đạt luật 2.
Cổng chỉ được gọi là chặn khi nhánh bắt buộc `kiem-ma` và đã có một PR cố ý sai bị chặn gộp.

### 3. Đề được soát trước commit đầu tiên

**Đạt khi:** đủ ba điều sau.

1. `DE` trỏ tới một bình luận `DE-BAI:` nằm trên đúng issue ghi ở `VIEC`, có dòng `CHAN-KHI` và chưa từng bị sửa.
2. Bình luận `SOAT-DE` mới nhất trước giờ gộp cho bình luận đề đó kết luận `DAT`, của bên khác bên dựng và chưa từng bị sửa.
3. Đã có một `SOAT-DE` kết luận `DAT` cho đề đó đăng trước commit đầu tiên của PR.

PR chỉ sửa tệp trong `docs/` được miễn luật này.

Máy không thấy được việc viết mã tại máy trước khi đề được soát.

Bên soát chỉ kết luận `KHONG_DAT` khi lỗi thuộc một trong bốn nhóm:

1. Loại lỗi đã nêu ở `CHAN-KHI`.
2. Vi phạm một điều MUST của Quality Gate hoặc một quy định trong `AGENTS.md`, hoặc bỏ một mục SHOULD của Quality Gate mà không nêu lý do.
3. Làm sai điều đề yêu cầu, hoặc làm hỏng chức năng đang chạy.
4. Làm mất dữ liệu, để dữ liệu lệch khi lỗi giữa chừng, lộ bí mật hoặc mở quyền cho người không được phép.

Điều khác ghi thành ghi chú, không chặn.

### 4. Tối đa ba vòng soát

Một vòng trượt là một bình luận `SOAT` kết luận `KHONG_DAT`. Đếm trên PR này cộng trên các PR cùng `VIEC` đã đóng mà không gộp. Số `vong <n>` chỉ để đọc, máy đếm theo bình luận.

**Đạt khi:** số vòng trượt không quá ba. Nếu quá ba, sau vòng trượt thứ ba và trước lượt soát kế tiếp phải có bình luận `ANH-CHO-VONG: <lời Chairman, ngày giờ>`.

### 5. Mỗi PR gắn một đầu việc

**Đạt khi:** dòng `VIEC` có đúng một số issue và issue đó tồn tại. Việc có mã trên AI Together thì ghi mã đó ở tiêu đề issue. Mọi PR của cùng việc dùng cùng một số issue.

### 6. Phần web đang chạy lần được về mã đã gộp

**Đạt khi:** `sourceSha` của `/api/health` là một commit trên nhánh, và không có commit nào chạm `src/`, `migrations/` hoặc `deploy/` đã nằm trên nhánh quá 72 giờ mà chưa thuộc bản đó.
Hoãn triển khai có chủ ý: mở issue nhãn `hoan-trien-khai` có dòng `HAN: yyyy-mm-dd` và mỗi commit được hoãn một dòng `HOAN: <40 ký tự sha>`. Chỉ các commit được liệt kê được miễn, tới hết hạn.

Số này là bản ứng dụng tự khai. Nó chỉ cho thấy độ lệch, không chứng minh máy chủ đang chạy đúng.

### 7. Việc giám sát quá hạn tự về Chairman

Issue giám sát mang nhãn `giam-sat` và có dòng `HAN: yyyy-mm-dd`. Điều phối nhận trong 48 giờ bằng một bình luận `NHAN: dieu-phoi | <tên phiên>`. Chỉ bình luận đúng dạng này được tính.

**Đạt khi:** với mọi issue `giam-sat` đang mở, bình luận `NHAN: dieu-phoi` đầu tiên được đăng trong 48 giờ kể từ lúc mở issue (hoặc issue mở chưa đủ 48 giờ), và chưa qua `HAN`.
Không đạt thì việc đó được đưa lên Chairman.

## Cách chấm

- Luật 1 đến 5 chấm trên PR gộp trong 7 ngày gần nhất và đạt khi mọi PR đều đạt. Không có PR nào thì ghi «không có mẫu».
- Luật 6 và 7 chấm trên trạng thái lúc đo.
- Nguồn đo là GitHub API của repo này và `/api/health`.
- Luật 1, 3, 4, 5 chỉ thấy được dòng khai. Chúng không chứng minh lượt soát kỹ hay sơ sài.

## Đổi luật

Chỉ Chairman duyệt. Mỗi đề nghị đổi kèm số đo. Bên giám sát đề nghị nhiều nhất một thay đổi mỗi tuần.
