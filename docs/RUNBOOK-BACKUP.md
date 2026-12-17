# Runbook — V4 «Sao lưu & Phục hồi thử định kỳ» (0.9.8)

Version 1.2 · 17/12/2026 · phạm vi: GIAO VIỆC 11 · lát V4 («sao lưu»; bổ sung mã lỗi `*-ERR-FLOCK-BIN` và `*-ERR-LOCK-FILE` ở §8)

**Trạng thái:** đã có mã job sao lưu (`scripts/backup-db.sh`), job phục hồi thử (`scripts/verify-backup.sh`), bộ 4 unit `systemd --user` giao ở trạng thái **TẮT** (`deploy/libetech-ai-os-backup.{service,timer}` và `deploy/libetech-ai-os-backup-verify.{service,timer}`), và mẫu cấu hình `deploy/backup.env.example`; chưa triển khai lên `d1-ai1`.

> **Giới hạn quan trọng (xem `docs/OPEN-QUESTIONS.md` OQ-72):** Lát V4 chỉ lưu bản sao tại đĩa cục bộ trên `d1-ai1` (`/home/iptech/.local/share/libetech-ai-os/backups`). **Chưa có bản sao ngoài máy (off-host).** Nếu hỏng ổ đĩa hoặc mất máy chủ `d1-ai1`, cả CSDL đang chạy lẫn các bản sao lưu cục bộ trên cùng đĩa sẽ mất cùng lúc. OQ-72 chọn phương án A ở mục 9–12. Chỉ nghiệm thu ngoài máy sau khi có đủ biên nhận thật.

## 0 · Số đo BẮT BUỘC phải lấy trước khi bật trên `d1-ai1`

Theo đo đạc 03/12/2026 trên `d1-ai1`, cụm PostgreSQL chạy bằng `systemd --user` (`libetech-os-postgres.service` dưới `iptech`), nhưng **chưa có số đo dung lượng đĩa trống và kích thước CSDL**. Trước khi bật hai timer sao lưu, người vận hành bắt buộc đo tại chỗ trên `d1-ai1`:

```bash
# 1. Dung lượng trống của phân vùng chứa /home/iptech/.local/share/libetech-ai-os và /tmp
df -h /home/iptech/.local/share/libetech-ai-os /tmp

# 2. Kích thước CSDL libetech_ai_os hiện tại (cả cluster và từng DB)
/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/psql \
  -h /home/iptech/.local/share/libetech-ai-os/socket -p 5547 -U iptech -d libetech_ai_os -X -c \
  "SELECT pg_database.datname, pg_size_pretty(pg_database_size(pg_database.datname)) AS size FROM pg_database ORDER BY pg_database_size(pg_database.datname) DESC;"
```

Kiểm tra đủ dự phòng trước khi bật:
- **Lưu trữ 7 bản cục bộ + tệp tạm khi chạy:** phân vùng chứa `LIBETECH_BACKUP_DIR` cần còn trống tối thiểu `(LIBETECH_BACKUP_KEEP + 2) × kích thước 1 bản dump` (mặc định `9 × kích thước dump`), và luôn lớn hơn ngưỡng kiểm trước khi dump (`max(2 × bản gần nhất, LIBETECH_BACKUP_MIN_FREE_BYTES)`).
- **Dung lượng cho bước phục hồi thử hằng tuần (`verify-backup.sh`):**
  - PostgreSQL cần đủ chỗ trống trong `PGDATA` cho một bản CSDL tạm ngang kích thước `libetech_ai_os` trong lúc chạy `verify-backup.sh` (CSDL tạm luôn bị `DROP DATABASE` khi kết thúc, kể cả khi lỗi).
  - `/tmp` (hoặc `LIBETECH_VERIFY_TMP_DIR` nếu `/tmp` là `tmpfs` nhỏ) cần đủ chỗ chứa 1 bản sao tệp `.dump` để ghim kiểm SHA-256.
- **Trần tự băm của bộ thu thập (`/ops/status`):** `ops-observe.env` mặc định `OPS_BACKUP_MAX_HASH_BYTES=536870912` (512 MiB). Nếu kích thước bản `.dump` tiến gần 512 MiB, cần tính toán tăng `OPS_BACKUP_MAX_HASH_BYTES` tương ứng (nếu vượt trần, bộ thu thập sẽ báo **«chưa đo»** thay vì tự giả xanh).
- **Vị trí thư mục sao lưu:** `LIBETECH_BACKUP_DIR` mặc định là `/home/iptech/.local/share/libetech-ai-os/backups` — nằm hoàn toàn **ngoài** mọi đường quét plugin Hermes (`/home/iptech/.hermes/...`) và **không** được là symlink. Cả hai script đều tự từ chối chạy nếu phát hiện symlink hoặc trùng đường quét Hermes.

## 1 · Tạo tệp cấu hình `backup.env` (quyền `0600`)

Sao chép mẫu `deploy/backup.env.example` thành tệp cấu hình riêng của chủ sở hữu `iptech`:

```bash
install -d -m 0700 /home/iptech/.local/share/libetech-ai-os/config
install -d -m 0700 /home/iptech/.local/share/libetech-ai-os/backups
install -m 0600 deploy/backup.env.example /home/iptech/.local/share/libetech-ai-os/config/backup.env
```

Kiểm tra các giá trị trong `/home/iptech/.local/share/libetech-ai-os/config/backup.env`:
- **Phương án khuyến nghị trên `d1-ai1`:** dùng socket cục bộ (`PGHOST=/home/iptech/.local/share/libetech-ai-os/socket`, `PGPORT=5547`, `PGUSER=iptech`, `PGDATABASE=libetech_ai_os`, xác thực `peer`, không lưu mật khẩu).
- **Nếu dùng kết nối TCP có mật khẩu:** đặt `PGPASSFILE` trỏ tới tệp quyền `0600`, **hoặc** dùng `LIBETECH_BACKUP_DATABASE_URL_FILE` trỏ tới tệp quyền `0600`. **Không bao giờ** nhúng mật khẩu vào tệp `.service` của systemd.
- Kiểm tra `LIBETECH_BACKUP_DIR` và `LIBETECH_BACKUP_VERIFY_RECEIPT` khớp từng ký tự với `OPS_BACKUP_DIR` và `OPS_BACKUP_VERIFY_RECEIPT` trong `/home/iptech/.local/share/libetech-ai-os/config/ops-observe.env`.
- Kiểm tra quyền tệp: `stat -c '%a %n' /home/iptech/.local/share/libetech-ai-os/config/backup.env` phải trả `600`.

## 2 · Cài 4 unit `systemd --user` (cài ở trạng thái TẮT trước)

```bash
install -m 0600 deploy/libetech-ai-os-backup.service ~/.config/systemd/user/
install -m 0600 deploy/libetech-ai-os-backup.timer ~/.config/systemd/user/
install -m 0600 deploy/libetech-ai-os-backup-verify.service ~/.config/systemd/user/
install -m 0600 deploy/libetech-ai-os-backup-verify.timer ~/.config/systemd/user/
systemctl --user daemon-reload
```

Chưa bật timer ở bước này — phải chạy tay thành công lần đầu và kiểm chứng đầy đủ các bước 3–5 bên dưới trước.

## 3 · Chạy tay lần đầu job sao lưu và kiểm `.sha256`

Chạy qua unit (để kiểm đúng `EnvironmentFile`, `UMask=0077`, và đường dẫn thực tế):

```bash
systemctl --user start libetech-ai-os-backup.service
systemctl --user status libetech-ai-os-backup.service --no-pager
journalctl --user -u libetech-ai-os-backup.service -n 20 --no-pager
```

Xác nhận kết quả:
1. Nhật ký chỉ in dòng JSON tóm tắt `{"event":"backup_db_done","archiveName":"libetech-ai-os-<UTC>.dump",...}` — **không** có chuỗi kết nối, mật khẩu hay dữ liệu bảng.
2. Kiểm tra quyền thư mục `700` và quyền `600` của cả `.dump` lẫn `.dump.sha256`:
   ```bash
   stat -c '%a %s %n' /home/iptech/.local/share/libetech-ai-os/backups \
     /home/iptech/.local/share/libetech-ai-os/backups/libetech-ai-os-*.dump*
   ```
3. Kiểm tra độc lập tổng kiểm SHA-256 trên tệp đã xuất bản:
   ```bash
   (cd /home/iptech/.local/share/libetech-ai-os/backups && sha256sum -c "$(ls -t libetech-ai-os-*.dump.sha256 | head -n 1)")
   ```
   Phải trả `<tên>.dump: OK`.
4. Kiểm tra không có tệp `.tmp.*` dở dang sót lại trong thư mục sao lưu.

## 4 · Chạy tay lần đầu phục hồi thử và kiểm biên nhận

```bash
systemctl --user start libetech-ai-os-backup-verify.service
systemctl --user status libetech-ai-os-backup-verify.service --no-pager
journalctl --user -u libetech-ai-os-backup-verify.service -n 20 --no-pager
```

Xác nhận kết quả:
1. Unit thoát mã `0`, stdout chỉ in JSON tóm tắt `{"event":"verify_backup_done",...,"passed":true,"matchedTables":...}` — **không** in đầu ra thô của `psql`/`pg_restore`.
2. Kiểm tra quyền `600` và nội dung biên nhận `latest-restore-receipt.json`:
   ```bash
   stat -c '%a %n' /home/iptech/.local/share/libetech-ai-os/backups/latest-restore-receipt.json
   cat /home/iptech/.local/share/libetech-ai-os/backups/latest-restore-receipt.json
   ```
   Phải có đủ 5 trường khớp `backupReceiptSchema`: `verifiedAt`, `archiveName`, `archiveSha256`, `passed: true`, `matchedTables`.
3. Xác nhận CSDL tạm `libetech_verify_*` đã được xoá hoàn toàn:
   ```bash
   /home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/psql \
     -h /home/iptech/.local/share/libetech-ai-os/socket -p 5547 -U iptech -d postgres -X -At -c \
     "SELECT datname FROM pg_database WHERE datname LIKE 'libetech_verify_%';"
   ```
   Phải trả về rỗng (0 dòng).

## 5 · Kiểm tra trang «Vận hành › Trạng thái» (`/ops/status`) chuyển xanh mục sao lưu

Chạy một lượt thu thập (hoặc đợi timer `libetech-ai-os-ops-observe.timer` 5 phút):

```bash
systemctl --user start libetech-ai-os-ops-observe.service
```

Mở `/ops/status` (bằng tài khoản quản trị hoặc BoM Tech) và xác nhận thẻ **«Sao lưu gần nhất»**:
- Trạng thái chuyển từ **«chưa đo»** sang **xanh** (`Đạt ngưỡng quan sát`).
- Hiện đúng tên tệp `.dump` mới nhất, SHA-256 khớp, kích thước > 0, và trạng thái phục hồi thử `Đã khớp SHA · Diễn tập (<N> bảng)`.
- Quy tắc màu của biên nhận phục hồi thử:
  - Biên nhận có `passed: false` cho **đúng bản sao lưu mới nhất** (trong vòng 8 ngày) → mục sao lưu chuyển **cảnh báo (không xanh)**.
  - Biên nhận cũ hơn 8 ngày hoặc thuộc bản sao lưu của ngày trước (ví dụ thứ Hai sau lần diễn tập Chủ nhật) → **không** hạ màu mục sao lưu nếu bản sao lưu ngày hôm nay còn mới (< 26 giờ) và khớp SHA-256; biên nhận chỉ hiển thị thông tin.

## 6 · Bật lịch tự động (chỉ khi có phê duyệt triển khai)

```bash
systemctl --user enable --now libetech-ai-os-backup.timer
systemctl --user enable --now libetech-ai-os-backup-verify.timer
systemctl --user list-timers 'libetech-ai-os-backup*' --no-pager
```

Lịch chạy:
- `libetech-ai-os-backup.timer`: hằng ngày lúc `02:30` giờ máy chủ (`Persistent=true`), giữ mặc định `7` bản mới nhất (`LIBETECH_BACKUP_KEEP`, tối thiểu `2`). Bản cũ chỉ bị xoá **sau** khi bản mới đã có `.sha256` khớp và được kiểm lại; luôn xoá cùng lúc cả cặp `.dump` + `.dump.sha256` và không bao giờ chạm các tệp không khớp mẫu tên.
- `libetech-ai-os-backup-verify.timer`: mỗi Chủ nhật lúc `03:30` giờ máy chủ (`Persistent=true`).

Tắt lịch khi cần bảo trì:
```bash
systemctl --user disable --now libetech-ai-os-backup.timer libetech-ai-os-backup-verify.timer
```

## 7 · Phục hồi thật từ bản sao lưu (sự cố thực tế)

**Không** dùng `scripts/verify-backup.sh` để phục hồi vào CSDL đang chạy (`verify-backup.sh` chỉ tạo/xoá CSDL tạm để kiểm chứng). Khi cần phục hồi thật trên máy chủ, **làm theo đúng từng bước tại `docs/RUNBOOK-RESTORE-AFTER-023.md` §3**:

1. Dừng mọi dịch vụ ghi vào CSDL (`libetech-ai-os.service`, `libetech-ai-os-outbox.timer`, `libetech-ai-os-ops-observe.timer`, và các unit ghi khác).
2. Chép bản lưu `.dump` đã chọn sang một đường dẫn riêng quyền `0600` và kiểm khớp `.sha256` bằng `sha256sum -c` (bước 2 của §3).
3. Tạo CSDL đích mới và áp toàn bộ migration đúng lược đồ của bản lưu (lưu ý OQ-69 nếu phục hồi bản lưu có lược đồ cũ hơn gói hiện tại).
4. Chạy `deploy/restore-plan.py --tables ...` từ `pg_restore --list` để lấy loại bản lưu (`post-023` hoặc `pre-023`) và chặn bản lưu thiếu bảng (bước 3 của §3).
5. Chạy `deploy/pre-restore.sql` để chắc chắn CSDL đích rỗng (bước 4 của §3).
6. Chạy đúng lệnh `pg_restore --exit-on-error --single-transaction --data-only --no-owner --disable-triggers` (bước 5 của §3).
7. Nếu loại là `pre-023`, kiểm tra không có `subject_thread_seq` rồi áp lại `migrations/023_thread_order.sql` (bước 6 của §3).
8. **Bắt buộc:** chạy `deploy/post-restore.sql` kèm `-c "SET libetech.archive_kind = '<loại>'"` và xác nhận thoát `0` cùng dòng cuối `{"post_restore" : "pass", ...}` (bước 7 của §3) trước khi bật lại bất kỳ dịch vụ nào.

## 8 · Xử lý mã lỗi thường gặp

| Mã lỗi trong `journalctl` | Nguyên nhân | Cách xử lý |
|---|---|---|
| `BACKUP-ERR-LOW-SPACE` | Chỗ trống nhỏ hơn `max(2 × bản gần nhất, LIBETECH_BACKUP_MIN_FREE_BYTES)` | Kiểm tra `df -h`, giải phóng đĩa; job không xoá bản cũ nào |
| `BACKUP-ERR-HERMES-PATH` / `BACKUP-ERR-DIR-SYMLINK` | `LIBETECH_BACKUP_DIR` là symlink hoặc nằm trong đường quét Hermes | Đổi sang thư mục thật ngoài `/home/iptech/.hermes` |
| `BACKUP-ERR-PGDUMP` | `pg_dump` thất bại (kết nối sai, PostgreSQL dừng, thiếu quyền) | Kiểm `libetech-os-postgres.service` và cấu hình trong `backup.env` (không in mật khẩu ra chat) |
| `BACKUP-ERR-LOCKED` / `VERIFY-ERR-LOCKED` | Một tiến trình sao lưu hoặc phục hồi thử khác đang giữ khoá tệp `flock` (`.backup.lock` / `.verify.lock`, quyền `0600`) | Đợi tiến trình đang chạy kết thúc; **khoá tự nhả khi tiến trình và các tiến trình con đã thoát** (kể cả `SIGKILL` hay mất điện), không cần xoá tệp khoá bằng tay; không ghi đè biên nhận hiện có |
| `BACKUP-ERR-FLOCK-BIN` / `VERIFY-ERR-FLOCK-BIN` | Không tìm thấy nhị phân `flock` hoặc tệp không có quyền thực thi (`LIBETECH_FLOCK_BIN` / `PATH`; xem `scripts/backup-db.sh:29`, `scripts/verify-backup.sh:36`) | Kiểm tra `command -v flock` (gói `util-linux`) và quyền thực thi; nếu dùng đường dẫn riêng, đặt `LIBETECH_FLOCK_BIN` hợp lệ trong `backup.env`, rồi chạy lại thủ công |
| `BACKUP-ERR-LOCK-FILE` / `VERIFY-ERR-LOCK-FILE` | Đường dẫn tệp khoá `$LIBETECH_BACKUP_DIR/.backup.lock` hoặc `.verify.lock` là symlink, thư mục hoặc không phải tệp thường (xem `scripts/backup-db.sh:170`, `scripts/verify-backup.sh:286`) | Xác nhận không có lượt sao lưu/diễn tập nào đang chạy (`systemctl --user is-active`), kiểm tra `ls -ld` / `stat` (gồm quyền và chủ sở hữu) trên `.backup.lock` và `.verify.lock`, điều tra và gỡ bỏ symlink/thư mục bất thường trước khi chạy lại (script tự tạo lại tệp khoá thường quyền `0600`) |
| `VERIFY-ERR-SHA-MISMATCH` | Bản `.dump` bị hỏng/đổi nội dung hoặc thiếu `.sha256` | Không dùng bản này để phục hồi; kiểm đĩa và chạy lại sao lưu |
| `VERIFY-ERR-DROP-TEMP-DB` | Không xoá được CSDL tạm (trên đường thành công biên nhận được ghi `passed=false`; trên đường lỗi mã được in thêm vào `journalctl` để giữ dấu vết) | Kiểm và dọn CSDL tạm sót bằng lệnh bên dưới; không bật xanh cho tới khi dọn xong và chạy lại `verify-backup.sh` |
| `PRE-RESTORE-01` / `POST-RESTORE-01` | Chạy `verify-backup.sh` bằng tài khoản không phải superuser hoặc phiên `replica` | Dùng tài khoản superuser (`iptech` qua socket cục bộ) |
| `POST-RESTORE-02..10` | Lỗi trigger, đánh số luồng `023`, khoá ngoại hoặc ghi thử sau nạp | Xem bảng mã tại `docs/RUNBOOK-RESTORE-AFTER-023.md` §4; không bật dịch vụ từ bản lưu lỗi |

### Kiểm tra và dọn CSDL tạm sót (khi gặp `VERIFY-ERR-DROP-TEMP-DB` hoặc sau mất điện)

Liệt kê mọi CSDL tạm mang tiền tố cấu hình (mặc định `libetech_verify_`):

```bash
/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/psql \
  -h /home/iptech/.local/share/libetech-ai-os/socket -p 5547 -U iptech -d postgres -X -At -c \
  "SELECT datname FROM pg_database WHERE datname LIKE 'libetech_verify_%';"
```

Nếu thấy CSDL tạm sót và chắc chắn không có lượt `libetech-ai-os-backup-verify.service` nào đang chạy, ngắt kết nối và xoá đích danh từng CSDL tạm (thay `<tên_csdl_tạm>` bằng tên thật từ câu lệnh trên; không bao giờ xoá `libetech_ai_os`):

```bash
/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/psql \
  -h /home/iptech/.local/share/libetech-ai-os/socket -p 5547 -U iptech -d postgres -X -v ON_ERROR_STOP=1 -c \
  "DROP DATABASE IF EXISTS \"<tên_csdl_tạm>\" WITH (FORCE);"
```

## 9 · OQ-72 A — chuẩn bị độc lập, mặc định tắt

A1 mã hóa toàn bộ dump V4, kể cả dữ liệu đã che tại `analytics.tech_source_notes_held`. Chỉ chuyển bản mã đến Mac mini do Chairman kiểm soát. Không đặt kho trong Drive, thư mục đồng bộ, phạm vi quét bot hoặc dịch vụ sao lưu khác. Đổi đích phải duyệt lại phạm vi. Hai PR chưa phải lệnh bật. Chỉ làm sau khi cả hai bản cùng giao thức đã được duyệt vận hành. Không thay bộ hai script và bốn unit V4.

Chạy từng khối trong Bash tương tác, giữ cùng phiên theo từng máy. Dán trọn một khối gồm cả hai dấu ngoặc nhọn khi có. Đợi lời nhắc rồi nhập từng giá trị trực tiếp ở terminal. Các lệnh hỏi đọc từ /dev/tty. Dừng nếu không có terminal riêng. Nếu mở phiên mới, đặt lại các biến đường dẫn ở bước đầu của máy đó. Mỗi khối phải kết thúc với mã 0. Sai điều kiện thì dừng tại bước đó, giữ bằng chứng, không chạy tiếp. Tên ổ `OQ72-PUBLIC` là thiết bị trung chuyển công khai được kiểm soát. `OQ72-KEY` và `OQ72-SPARE` là hai ổ khác nhau, đã mã hóa, bật kiểm quyền sở hữu. Chuẩn bị sẵn bản phát hành đã duyệt và hai base image có biên nhận nguồn riêng. Không sao chép khóa qua chat.

1. **BoM Tech, máy chuẩn bị.** Kiểm [bản phát hành age 1.4.0](https://github.com/FiloSottile/age/releases/tag/v1.4.0) và bằng chứng Sigsum theo quy trình xác minh phần mềm của tổ chức. Giải nén đúng kiến trúc cho Linux, Mac và máy ngoại tuyến. Mỗi thư mục `linux`, `mac`, `offline` trên ổ công khai có hai tệp thực thi đã xác minh. Từ bản đã kiểm, lập danh sách SHA-256 của từng **tệp thực thi**, bàn giao số đo qua kênh độc lập với ổ. Dừng nếu chỉ có mã băm của tệp nén hoặc chưa xác nhận nguồn.

```bash
set -euo pipefail
umask 077
cd /Volumes/OQ72-PUBLIC
for platform in linux mac offline; do
  shasum -a 256 "$platform/age" "$platform/age-keygen"
done
```

2. **Máy chủ Linux, tài khoản dịch vụ V4.** Đặt ổ công khai tại `/mnt/oq72-public`. Lịch V4 02:30 dùng giờ máy. Phải thấy UTC hoặc Etc/UTC, độ lệch +0000 và đồng bộ NTP trước khi dùng mốc 09:45 Việt Nam. Dừng nếu giờ khác, thiếu chỗ cho V4, ba ngày bản mã và tệp tạm, hoặc chưa có cặp V4 mới khớp SHA. Kiểm thư mục ứng dụng chứa đúng bản đã duyệt.

```bash
{
set -euo pipefail
umask 077
B="$HOME/.local/share/libetech-ai-os"
P=/mnt/oq72-public
A="$HOME/.local/libexec/libetech/age/1.4.0"
uname -sm
timedatectl show -p Timezone --value | grep -Ex 'UTC|Etc/UTC'
test "$(date +%z)" = +0000
test "$(timedatectl show -p NTPSynchronized --value)" = yes
python3 -c 'import sys,os;assert sys.version_info>=(3,9) and hasattr(os,"memfd_create")'
df -h "$B"
test -x "$B/app/scripts/offhost-serve.sh"
test -f "$B/app/deploy/offhost-policy.json"
test -f "$B/config/backup.env"
test "$(stat -c %a "$B/config/backup.env")" = 600
test "$(stat -c %a "$B/backups")" = 700
date -u
systemctl --user list-timers 'libetech-ai-os-backup*'
read -rp 'SHA-256 age Linux đã đối chiếu độc lập? ' AGE_SHA </dev/tty
printf '%s  %s\n' "$AGE_SHA" "$P/linux/age" | sha256sum -c -
install -d -m 700 "$A"
install -m 700 "$P/linux/age" "$A/age"
printf '%s  %s\n' "$AGE_SHA" "$A/age" | sha256sum -c -
"$A/age" --version | grep -Ex 'v?1\.4\.0'
}
```

3. **Chairman, máy macOS tách mạng.** Tắt mạng vật lý, không dùng terminal ghi phiên. Cài cả hai công cụ từ bản đúng kiến trúc sau khi nhập SHA của mỗi tệp. Cần hai lần xác nhận khớp trước và sau cài. Dừng khi sai phiên bản, sai SHA, hoặc một ổ khóa chưa mã hóa.

```bash
{
set -euo pipefail
umask 077
P=/Volumes/OQ72-PUBLIC
K=/Volumes/OQ72-KEY
S=/Volumes/OQ72-SPARE
A="$HOME/.local/oq72-age-1.4.0"
uname -sm
diskutil info "$K"
diskutil info "$S"
install -d -m 700 "$A"
for bin in age age-keygen; do
  read -rp "SHA-256 đã duyệt cho $bin trên máy offline? " pin </dev/tty
  printf '%s  %s\n' "$pin" "$P/offline/$bin" | shasum -a 256 -c -
  install -m 700 "$P/offline/$bin" "$A/$bin"
  printf '%s  %s\n' "$pin" "$A/$bin" | shasum -a 256 -c -
  "$A/$bin" --version | grep -Ex 'v?1\.4\.0'
done
}
```

4. **Chairman, vẫn trên máy tách mạng.** Sinh đúng một khóa mới trên ổ rời. Không in khóa bí mật, không chép lên máy chủ hoặc ổ trong của Mac. Cất hai ổ riêng biệt sau khi xác minh hai bản trùng. Chỉ tệp công khai và SHA của nó rời máy qua hai kênh riêng. Dừng nếu một tệp đích đã có, tên ổ sai hoặc không thể xác nhận hai bản.

```bash
test ! -e "$K/oq72.agekey"
test ! -e "$S/oq72.agekey"
test ! -e "$P/recipient.pub"
"$A/age-keygen" -o "$K/oq72.agekey"
chmod 600 "$K/oq72.agekey"
install -m 600 "$K/oq72.agekey" "$S/oq72.agekey"
cmp "$K/oq72.agekey" "$S/oq72.agekey"
"$A/age-keygen" -y "$K/oq72.agekey" > "$P/recipient.pub"
test "$(wc -l < "$P/recipient.pub" | tr -d ' ')" = 1
shasum -a 256 "$P/recipient.pub"
diskutil unmount "$S"
diskutil unmount "$K"
diskutil unmount "$P"
```

5. **Mac mini, tài khoản chuẩn chuyên dụng do quản trị tạo trong Users & Groups.** Đăng nhập vào chính tài khoản này. Xác minh FileVault bật, giờ Việt Nam +0700, đồng hồ đồng bộ, HOME cục bộ không khoảng trắng. Cần Python 3.9+, Docker Desktop cục bộ, dung lượng tối thiểu cho kho và phần dự trữ. Lệnh dưới dành cho cài mới. Nếu đã có kho, dừng để kiểm kê. Đặt gói đã duyệt dạng thư mục `release` tại ổ công khai. Cài age theo pin riêng cho Mac. Phải thấy 1.4.0 và kiểm được tệp chính sách.

```bash
{
set -euo pipefail
umask 077
P=/Volumes/OQ72-PUBLIC
R="$HOME/.libetech-pull"
L=com.liberico.libetech-offhost-pull
uname -sm
fdesetup status
pmset -g
test "$(date +%z)" = +0700
df -h "$HOME"
python3 -c 'import sys;assert sys.version_info>=(3,9)'
test ! -e "$R"
install -d -m 700 "$R" "$R/archives" "$R/logs"
cp -R "$P/release" "$R/release"
test -f "$R/release/deploy/offhost-policy.json"
test -f "$R/release/deploy/macos/offhost-drill.sh"
read -rp 'SHA-256 age macOS đã xác minh? ' MAC_SHA </dev/tty
printf '%s  %s\n' "$MAC_SHA" "$P/mac/age" | shasum -a 256 -c -
install -m 700 "$P/mac/age" "$R/age"
printf '%s  %s\n' "$MAC_SHA" "$R/age" | shasum -a 256 -c -
"$R/age" --version | grep -Ex 'v?1\.4\.0'
}
```

## 10 · Ghép đường kéo, ghim máy chủ và image

1. **Mac mini.** Tạo khóa SSH riêng không mật khẩu cho launchd, hoàn toàn khác khóa giải mã. Không dùng khóa quản trị, không đưa vào agent. Chuyển đúng tệp công khai qua ổ và gửi vân tay qua kênh độc lập. Dừng nếu có khóa cũ hoặc quyền sai.

```bash
test ! -e "$R/pull_identity"
ssh-keygen -q -t ed25519 -N '' -C oq72-v4 -f "$R/pull_identity"
chmod 600 "$R/pull_identity"
test "$(stat -f %Lp "$R/pull_identity")" = 600
ssh-keygen -lf "$R/pull_identity.pub" -E sha256
cp "$R/pull_identity.pub" "$P/pull_identity.pub"
diskutil unmount "$P"
```

2. **Máy chủ, tài khoản dịch vụ.** Nhận đúng hai khóa **công khai**. Đối chiếu SHA người nhận và vân tay SSH với bản độc lập. Quản trị xác nhận sshd hỗ trợ `restrict`, không nhận HOME, biến khởi động shell hoặc lệnh tùy biến. Kiểm lại đường dẫn bản phát hành và chỉ thêm đúng một dòng vào cuối tệp. Dừng nếu đã có khóa hoặc vân tay lệch. Không sửa các khóa hiện hữu.

```bash
{
read -rp 'SHA-256 recipient.pub từ Chairman? ' RECIPIENT_SHA </dev/tty
printf '%s  %s\n' "$RECIPIENT_SHA" "$P/recipient.pub" | sha256sum -c -
test ! -e "$B/config/recipient.pub"
install -m 600 "$P/recipient.pub" "$B/config/recipient.pub"
read -rp 'Vân tay SHA256 khóa kéo đã xác minh? ' PULL_FP </dev/tty
test "$(ssh-keygen -lf "$P/pull_identity.pub" -E sha256 | awk '{print $2}')" = "$PULL_FP"
test "$(wc -l < "$P/pull_identity.pub")" -eq 1
read -r kind pub comment < "$P/pull_identity.pub"
test "$kind" = ssh-ed25519
test "$comment" = oq72-v4
install -d -m 700 "$HOME/.ssh"
keys="$HOME/.ssh/authorized_keys"
test ! -L "$keys"
touch "$keys"
chmod 600 "$keys"
if grep -Fq "$pub" "$keys"; then exit 1; fi
printf '\nrestrict,command="%s" ssh-ed25519 %s oq72-v4\n' "$B/app/scripts/offhost-serve.sh" "$pub" >> "$keys"
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256
}
```

3. **Mac mini.** Dùng tuyến SSH và cổng do quản trị xác nhận. Pin vân tay khóa máy chủ lấy từ console máy chủ ở bước 2. `ssh-keyscan` chỉ thu bản ứng viên. Không chấp nhận lần đầu tự động. Tệp đích chỉ chứa alias `oq72-v4`, thuật toán và khóa đã kiểm. Dừng nếu nhiều khóa khác nhau hoặc không khớp.

```bash
{
read -rp 'Máy SSH đã duyệt? ' HOST </dev/tty
read -rp 'Cổng SSH? ' PORT </dev/tty
read -rp 'Tài khoản dịch vụ? ' ACCOUNT </dev/tty
read -rp 'Vân tay SHA256 host từ console? ' HOST_FP </dev/tty
ssh-keyscan -T 10 -p "$PORT" -t ed25519 "$HOST" 2>/dev/null | awk '$2=="ssh-ed25519"{print "oq72-v4",$2,$3}' | sort -u > "$R/host.candidate"
test "$(wc -l < "$R/host.candidate" | tr -d ' ')" = 1
test "$(ssh-keygen -lf "$R/host.candidate" -E sha256 | awk '{print $2}')" = "$HOST_FP"
test ! -e "$R/known_hosts"
install -m 600 "$R/host.candidate" "$R/known_hosts"
}
```

4. **Mac mini, Docker Desktop cục bộ.** Đối chiếu tên và socket của context. Không chấp nhận biến `DOCKER_*` ghi đè. Nạp trước hai base image qua quy trình phân phối đã duyệt, đối chiếu ID độc lập, không tải ở bước này. Dựng từ Dockerfile của repo, không gửi thư mục làm việc làm build context. Phải có ID image nội bộ, PostgreSQL 16, Python, flock. Dừng nếu context khác, thiếu công cụ, sai image hoặc Docker không đủ RAM cho giới hạn 5 GiB. Không tháo giới hạn để chạy.

```bash
{
if env | cut -d= -f1 | grep -q '^DOCKER_'; then exit 1; fi
SOCK="$HOME/.docker/run/docker.sock"
test -S "$SOCK" && test ! -L "$SOCK"
test "$(stat -f %u "$SOCK")" = "$(id -u)"
test "$(docker context inspect --format '{{.Name}} {{.Endpoints.docker.Host}}')" = "desktop-linux unix://$SOCK"
D=(docker --host "unix://$SOCK")
read -rp 'ID sha256 của base Python đã duyệt? ' PY_BASE_ID </dev/tty
read -rp 'ID sha256 của base PG16 đã duyệt? ' PG_BASE_ID </dev/tty
test "$("${D[@]}" image inspect python:3.12-slim --format '{{.Id}}')" = "$PY_BASE_ID"
test "$("${D[@]}" image inspect postgres:16 --format '{{.Id}}')" = "$PG_BASE_ID"
"${D[@]}" build --network=none --pull=false --iidfile "$R/image.id" - < "$R/release/deploy/macos/offhost.Dockerfile"
IMAGE="$(cat "$R/image.id")"
test "$("${D[@]}" image inspect "$IMAGE" --format '{{.Id}}')" = "$IMAGE"
"${D[@]}" run --rm --pull=never --network=none --read-only --user=postgres --entrypoint /bin/bash "$IMAGE" -ec 'command -v flock && python3 -V && postgres --version | grep " 16\."'
}
```

5. **Mac mini.** Ghim cả hai mã băm và thông số đích vào tệp riêng. Đặt trần kho 64 GiB, dự trữ 20 GiB. Giữ lịch ở trạng thái chưa nạp. Kiểm đường dẫn log tuyệt đối thuộc tài khoản hiện tại. Dừng nếu plist sai, còn chỗ giữ đường dẫn mẫu hoặc quyền sai.

```bash
python3 - "$R" "$HOST" "$PORT" "$ACCOUNT" "$MAC_SHA" "$IMAGE" <<'PY'
import json,sys,re
from pathlib import Path
r,host,port,user,age,image=sys.argv[1:]
assert re.fullmatch('[a-f0-9]{64}',age) and re.fullmatch('sha256:[a-f0-9]{64}',image)
assert re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}',host) and 0<int(port)<65536
assert re.fullmatch('[a-z_][a-z0-9_-]{0,31}',user)
with (Path(r)/'config.json').open('x') as f:
    json.dump(dict(enabled=False,host=host,port=int(port),user=user,ageSha256=age,image=image,
                   maxStoreBytes=64*1024**3,minFreeBytes=20*1024**3),f)
PY
test "$(stat -f %Lp "$R/config.json")" = 600
touch "$R/logs/pull.log" "$R/logs/pull.err"
chmod 600 "$R/logs/pull.log" "$R/logs/pull.err"
mkdir -p "$HOME/Library/LaunchAgents"
PL="$HOME/Library/LaunchAgents/$L.plist"
test ! -e "$PL"
install -m 600 "$R/release/deploy/macos/$L.plist" "$PL"
plutil -replace StandardOutPath -string "$R/logs/pull.log" "$PL"
plutil -replace StandardErrorPath -string "$R/logs/pull.err" "$PL"
plutil -lint "$PL"
test "$(plutil -extract StandardOutPath raw "$PL")" = "$R/logs/pull.log"
test "$(plutil -extract StandardErrorPath raw "$PL")" = "$R/logs/pull.err"
```

6. **Máy chủ.** Chỉ sau phê duyệt vận hành, xác nhận V4 có bản hợp lệ và Mac sẵn sàng. Chép hai unit riêng và thêm đúng ba dòng vào cấu hình, giữ nguyên byte của các dòng V4. Dùng lệnh dưới cho lần cài đầu có cờ chưa bật. Dừng nếu kho đã có dữ liệu cần chuyển đổi, thiếu bản sao cấu hình, cờ bật sẵn hoặc trùng. Kiểm timer trỏ đúng 09:45 giờ Việt Nam, tức 02:45 UTC. Hai timer V4 vẫn giữ lịch.

```bash
test "$(date +%z)" = +0000
test "$(timedatectl show -p NTPSynchronized --value)" = yes
test ! -L "$B/backups-offhost"
install -d -m 700 "$B/backups-offhost" "$HOME/.config/systemd/user"
test -z "$(ls -A "$B/backups-offhost")"
for unit in service timer; do
  install -m 600 "$B/app/deploy/libetech-ai-os-offhost.$unit" "$HOME/.config/systemd/user/"
done
python3 - "$B/config/backup.env" "$AGE_SHA" "$RECIPIENT_SHA" <<'PY'
import sys,os,re
from pathlib import Path
p=Path(sys.argv[1])
assert not p.is_symlink() and p.is_file()
raw=p.read_bytes()
keys=['LIBETECH_OFFHOST_ENABLED','LIBETECH_OFFHOST_AGE_SHA256','LIBETECH_OFFHOST_RECIPIENT_SHA256']
assert all(re.fullmatch('[a-f0-9]{64}',v) for v in sys.argv[2:])
lines=raw.splitlines(keepends=True)
for key in keys:
    old=[x for x in lines if x.startswith(key.encode()+b'=')]
    assert len(old)<=1
    if key==keys[0] and old:
        assert old[0].strip().split(b'=',1)[1] in (b'0',b'"0"',b"'0'")
    lines=[x for x in lines if x not in old]
with p.with_name('backup.pre-oq72').open('xb') as f:
    f.write(raw)
    f.flush()
    os.fsync(f.fileno())
tmp=p.with_name('backup.oq72-new')
with tmp.open('xb') as f:
    f.write(b''.join(lines)+b'\n')
    for key,value in zip(keys,['1',*sys.argv[2:]]):
        f.write((key+'='+value+'\n').encode())
    f.flush()
    os.fsync(f.fileno())
os.replace(tmp,p)
PY
systemctl --user daemon-reload
systemctl --user enable --now libetech-ai-os-offhost.timer
systemctl --user list-timers 'libetech-ai-os-*backup*' 'libetech-ai-os-offhost.timer'
```

## 11 · Kiểm một lượt kéo và một lần diễn tập

1. **Máy chủ, sau lượt 09:45.** Đối chiếu giờ kết thúc với lượt V4 cùng ngày. Cần `Result=success`, mã 0, bản mã mới có đủ metadata và SHA khớp. Nếu V4 bận, bộ xuất thử tối đa ba lần cách nhau năm phút. Dừng nếu thấy bản quá hạn, lỗi xuất hoặc cảnh báo dọn. Không khởi động tay V4.

```bash
systemctl --user show libetech-ai-os-offhost.service -p Result -p ExecMainStatus -p ExecMainExitTimestamp
journalctl --user -u libetech-ai-os-offhost.service --since today --no-pager -o cat | grep '^OFFHOST_' || true
cd "$B/backups-offhost"
latest="$(ls -1t libetech-ai-os-*.dump.age | head -1)"
test -s "$latest.meta.json"
sha256sum -c "$latest.sha256"
```

2. **Mac mini.** Sau khi bước 1 đạt và được duyệt bật, nạp LaunchAgent. Lượt `RunAtLoad` chạy ngay. Lịch cố định 10:00, 10:20, 10:40 theo giờ Mac. Khi thức dậy các mốc lỡ có thể gộp lại. Lỗi kết nối lúc lấy danh sách được thử lại hai lần, cách 30 giây. FileVault chưa mở hoặc chưa đăng nhập có thể làm lỡ lịch. Phải thấy `PULL_OK` với số dương, mã thoát 0, không có lỗi mới. Dừng nếu chỉ có `PULL_OK 0` hoặc mã lỗi. Không nạp hai lần.

```bash
python3 - "$R/config.json" <<'PY'
import json,sys,os
from pathlib import Path
p=Path(sys.argv[1])
data=json.loads(p.read_text())
assert data['enabled'] is False
data['enabled']=True
tmp=p.with_name('config.new')
with tmp.open('x') as f:
    json.dump(data,f)
    f.flush()
    os.fsync(f.fileno())
os.replace(tmp,p)
PY
launchctl bootstrap "gui/$(id -u)" "$PL"
launchctl print "gui/$(id -u)/$L" | grep -E 'state =|last exit code|runs ='
tail -n 5 "$R/logs/pull.log" "$R/logs/pull.err"
```

3. **Máy chủ rồi Mac mini.** Lấy tên, SHA-256 và giờ của đúng ACK mới từ máy chủ. Mac nhập **tên tệp và SHA công khai nội bộ** vừa đối chiếu. Không chuyển khóa. So trùng tên, hash, thời điểm nhận sau dump và giờ quan sát. Phải thấy `ACK_MATCH`. Nếu không trùng, giữ nguyên cả hai bản để điều tra, không sửa sidecar.

```bash
# Máy chủ
python3 -IB - "$B/backups-offhost" "$latest" <<'PY'
import datetime as dt, json,sys,re
from pathlib import Path
d=Path(sys.argv[1])
a=json.loads((d/'offhost-receipt.json').read_text())
n=a['name']
assert n==sys.argv[2]
match=re.fullmatch(r'libetech-ai-os-(\d{8}T\d{6}Z)(?:-(?:0[1-9]|[1-9]\d))?\.dump\.age',n)
assert match and re.fullmatch('[a-f0-9]{64}',a['sha256'])
captured=dt.datetime.strptime(match[1],'%Y%m%dT%H%M%SZ').replace(tzinfo=dt.timezone.utc)
received=dt.datetime.fromisoformat(a['receivedAt'].replace('Z','+00:00'))
now=dt.datetime.now(dt.timezone.utc)
assert captured<=received<=now and now-captured<=dt.timedelta(hours=26)
assert a==json.loads((d/(n+'.ack.json')).read_text())
assert a['sha256']==json.loads((d/(n+'.meta.json')).read_text())['sha256']
print(n,a['sha256'],a['receivedAt'])
PY
```

```bash
{
# Mac mini
read -rp 'Tên bản mã từ ACK? ' NAME </dev/tty
read -rp 'SHA-256 bản mã từ ACK? ' EXPECTED </dev/tty
python3 -IB - "$R" "$NAME" "$EXPECTED" <<'PY'
import sys,runpy
from pathlib import Path
r,n,expected=sys.argv[1:]
m=runpy.run_path(str(Path(r)/'release/deploy/macos/offhost_mac.py'))
m['pair'](n,expected)
print('ACK_MATCH')
PY
}
```

4. **Chairman trực tiếp tại Mac mini.** Chọn bản ngày 1 theo giờ Việt Nam mỗi tháng, chậm nhất 35 ngày giữa các lần diễn tập. Nếu dùng bản tháng khác, kiểm lại SHA với biên nhận riêng `<tên>.ack.json`. Chỉ gắn ổ khóa khi thực sự diễn tập. Chạy trong shell con để tháo ổ kể cả khi lệnh lỗi. Phải thấy `DRILL_OK`, biên nhận khớp ID lần chạy ở cả hai máy và không còn container. Dừng nếu tháo ổ thất bại hoặc còn container chưa kiểm.

```bash
(
  set -euo pipefail
  trap 'diskutil unmount /Volumes/OQ72-KEY' EXIT
  "$HOME/.libetech-pull/release/deploy/macos/offhost-drill.sh" "$NAME" /Volumes/OQ72-KEY/oq72.agekey
)
python3 -IB - "$R" "$NAME" "$EXPECTED" <<'PY'
import json,sys
from pathlib import Path
d=Path(sys.argv[1])
row=json.loads((d/'offhost-drill.json').read_text())
assert row==json.loads((d/'drills'/(row['runId']+'.json')).read_text())
assert row['passed'] and row['name']==sys.argv[2] and row['sha256']==sys.argv[3]
assert row['matchedTables']==json.loads((d/'release/deploy/offhost-policy.json').read_text())['matchedTables']
print(row['runId'],row['matchedTables'],row['verifiedAt'])
PY
docker --host "unix://$HOME/.docker/run/docker.sock" ps -a --filter name=oq72-drill- --format '{{.Names}}'
```

5. **Máy chủ và trình duyệt vận hành.** Đối chiếu ID, giờ diễn tập, SHA và số bảng. Cần 81 bảng ở phiên bản này, 0 CSDL tạm trong container và ACK diễn tập khớp. Số bảng dùng chung nằm trong `deploy/offhost-policy.json`, đối chiếu lại bằng biên nhận V4 của đúng schema khi có migration. Dừng nếu lệch.

```bash
python3 - "$B/backups-offhost" <<'PY'
import json,sys
from pathlib import Path
d=Path(sys.argv[1])
r=json.loads((d/'offhost-drill.json').read_text())
assert r==json.loads((d/('drill-'+r['runId']+'.json')).read_text())
assert r['passed'] and r['drillSha256']==r['sha256']==json.loads((d/(r['name']+'.ack.json')).read_text())['sha256']
print(r['runId'],r['matchedTables'],r['verifiedAt'],r['drillReceivedAt'])
PY
```

Trên `/ops/status`, V4 giữ màu riêng. Dòng ngoài máy hiện «Chưa bật» hoặc «Chưa đo» khi thiếu bằng chứng. Tuổi dump gốc trên 26 giờ, SHA sai, diễn tập hỏng hay quá 35 ngày làm dòng ngoài máy và tổng thể đỏ. Khi thẻ đỏ, phân biệt «Bản mã hoặc SHA không khớp», «Diễn tập chưa đạt», «Lỗi biên nhận» và «Quá hạn sao lưu hoặc diễn tập». Kiểm ca lỗi trong lab. Khi schema đổi, fixture PostgreSQL 16 đối chiếu số bảng từ các migration với chính sách, loại public.schema_migrations. Chỉ sửa số đã ghim trong deploy/offhost-policy.json sau khi xác minh số bảng từ một lần phục hồi độc lập. Chỉ đóng OQ-72 sau **hai lượt tự kéo liên tiếp đúng hạn trên hai dump khác nhau**, có ACK, diễn tập thật trên Mac đạt và kiểm cả xanh lẫn đỏ. Lượt cài, ACK lặp và dữ liệu giả không đủ để đóng.

## 12 · Giới hạn, sự cố và thu hồi

1. **Mac mini.** Đọc hai log và dung lượng trước mọi can thiệp. Chỉ tự xử lý khi đích, vân tay và dung lượng đúng. Danh sách tối đa 32 mục, 540 MiB mỗi bản, 2.160 MiB tải mới mỗi lượt. Danh sách lớn vẫn được đọc. Ưu tiên bản mới nhất khi vượt hạn mức, tính cả GET lỗi vào số byte dự trù, không tính lại bản đã lưu khi kiểm và ACK lại. Khi thấy `PULL_PENDING N`, còn N bản chờ. `OFFHOST_TRANSFER_PENDING` hoặc mã lỗi đầu tiên kết thúc lượt với mã khác 0, chưa dọn. Lượt sau ưu tiên phần chờ còn có trong danh sách, dùng `transfer-next` làm gợi ý thứ tự. Không dùng gợi ý đó để chọn đường dẫn. Hết cửa sổ 72 giờ thì báo thiếu bản. Mỗi ngày dữ liệu Việt Nam tối đa hai bản, kể cả lượt trước và bản cô lập. Mac kiểm trần toàn kho và mức dự trữ trước khi tải. `OFFHOST_CAPACITY` buộc dừng, không xóa bản cũ lấy chỗ. `OFFHOST_LOCAL_PAIR` báo mục hỏng hoặc xung đột. Kiểm `.quarantine-*`, giữ nguyên bằng chứng. Lượt sau được tải lại khi còn chỗ và còn suất thứ hai của ngày. Một cặp cục bộ hợp lệ có SHA khác vẫn buộc dừng mục đó.

Trước khi chuyển một lô hết hạn sang vùng chờ xóa, cả lệnh dọn riêng và lượt kéo đều lấy giờ UTC mới trên stderr của `list` qua SSH đã ghim. Chỉ Mac quyết định mục cần dọn. `OFFHOST_CLOCK` dừng dọn khi có ngày tương lai, đồng hồ lùi quá 60 giây trong lượt, lệch máy chủ trên 60 giây, thiếu hoặc trùng mốc `OFFHOST_UTC`, hoặc không lấy được mẫu trong 30 giây. Nếu thời gian thực tăng vượt đồng hồ đơn điệu hơn 60 giây, `OFFHOST_WAKE_OR_CLOCK` có thể do máy vừa thức. Giữ bản đã tải, kiểm NTP rồi chờ lượt tiếp theo. Cả hai lỗi giờ đều chặn dọn. Giáp nửa đêm dùng ngày Việt Nam sớm hơn. Kiểm đồng bộ giờ trên cả hai máy và kết nối trước khi thử lại. Hai đồng hồ cùng sai có thể vượt phép kiểm này. Mỗi lượt dọn tối đa tám bản đủ điều kiện, cũ nhất trước, giữ bản gần nhất và bản tháng gần nhất đã diễn tập đạt. Nếu còn tồn, để lượt sau tính lại và dọn tiếp.

```bash
R="$HOME/.libetech-pull"
tail -n 50 "$R/logs/pull.log" "$R/logs/pull.err"
du -sh "$R/archives"
df -h "$R"
date
find "$R/archives" -maxdepth 1 -name '.quarantine-*' -print
```

Lượt kéo lỗi không tự dọn bản hết hạn. Nếu hết dung lượng, trước hết kiểm đĩa, hạn mức theo ngày, đồng hồ và các điểm phục hồi phải giữ. Khi đã được duyệt dọn bản hết hạn, có thể chạy riêng trên Mac mini trong phiên vận hành. Lệnh này có thể xóa bản đủ điều kiện, vẫn cần kết nối lấy giờ và vẫn áp chính sách giữ bản. Dừng nếu không xác minh được mốc bảo vệ. Nếu chưa đủ chỗ sau khi dọn, tăng dung lượng đã duyệt hoặc báo vận hành.

```bash
/bin/bash "$HOME/.libetech-pull/release/deploy/macos/offhost-retention.sh"
```

Mac dọn các thư mục `.incoming-*` hoặc `.deleting-*` dở khi giữ khóa riêng. Sau khi kéo, Mac áp dụng hợp của 30 ngày, 8 Chủ nhật, ngày 1 trong 12 tháng và bản mới nhất. Giữ điểm ngày 1 đã diễn tập đạt gần nhất tới khi có điểm tháng mới hơn cũng đã kiểm đạt. Bản hỏng được cô lập. Máy chủ không có lệnh xóa trên Mac. Không lấy ngày ACK làm ngày dump.

2. **Máy chủ và Mac mini.** `OFFHOST_LIST_INCOMPLETE` báo máy chủ bỏ qua bản thiếu hoặc hỏng. Kiểm tình trạng xuất bản và metadata tại máy chủ, giữ nguyên bằng chứng. Mac xử lý tiếp các bản hợp lệ khi có lỗi từng mục, ghi ACK sau khi kiểm đĩa, báo mã lỗi đầu tiên khi kết thúc và bỏ qua dọn khi lượt kéo lỗi. Khi `OFFHOST_LIST`, `GET`, `CHECKSUM`, `ACK`, kiểm tuyến, vân tay đã duyệt, quyền 0600/0700 và biên nhận. Máy chủ chỉ nhận bốn dạng `list`, `get NAME`, `ack NAME SHA256`, `ack-drill NAME SHA256 COUNT true|false RUN_ID`. Dùng cả hai bản vòng 5 để nhận cảnh báo phục hồi ACK trên Mac. SHA lấy từ biên nhận lúc diễn tập. Máy chủ so với ACK tải trước khi ghi, từ chối thiếu hoặc lệch SHA. Không dùng lại biên nhận máy chủ thiếu trường `drillSha256` để nghiệm thu. Hết 72 giờ máy chủ từ chối truyền, dọn khi bộ xuất chạy. `OFFHOST_PRUNE_INCOMPLETE` cần kiểm tồn dư riêng. Đĩa đầy có thể ảnh hưởng V4. Lỡ hạn thì ghi nhận khoảng trống, không sửa đồng hồ. Khi SSH thoát thành công và trả đúng một dòng OK, Mac chỉ ghi các mã cảnh báo khớp nguyên dòng kết thúc bằng LF. Kiểm banner SSH trong môi trường thử, kể cả khi dài hơn 1 KiB. Nội dung chẩn đoán thô không được ghi vào nhật ký.

| Mã cảnh báo | Đối chiếu |
|---|---|
| `OFFHOST_ACK_RECOVERED` | Kiểm con trỏ với biên nhận tải hợp lệ mới nhất và giờ nhận gốc. |
| `OFFHOST_DRILL_RECOVERED` | Kiểm biên nhận diễn tập mới nhất theo giờ thực hiện, kể cả lần thất bại. So ID, SHA, giờ thực hiện và giờ nhận đầu tiên. |
| `OFFHOST_CIPHER_MISSING` | Giữ con trỏ hợp lệ mới hơn. Tìm nguyên nhân mất bản mã. ACK cũ không chứng minh kho hiện đủ. |
| `OFFHOST_V4_TIMESTAMP_SKIPPED` | Kiểm tên tệp và giờ máy chủ trong nhật ký bộ xuất. Bộ xuất vẫn yêu cầu một cặp V4 hợp lệ trong hạn. |
| `OFFHOST_CIPHER_REVERIFIED` | Kiểm lý do đổi danh tính tệp. Chỉ bộ xuất được ghim lại sau khi băm toàn bộ, khớp metadata, tệp SHA và ACK riêng nếu có. |

Giữ các tệp `invalid-ack-*.bin` và `invalid-drill-*.bin` trên máy chủ ở quyền 0600. Tệp có phần `-link-` chứa nguyên byte liên kết. Chỉ cho thu hẹp quyền con trỏ do chính tài khoản dịch vụ sở hữu, một liên kết và quyền 0604, 0640 hoặc 0644. Thư mục, liên kết cứng hoặc biên nhận riêng bị hỏng cần vận hành xử lý. Đừng xóa chứng cứ để đổi màu thẻ.

Khi chỉ mất ACK kéo, chờ lần tự kéo kiểm lại. Nếu `OFFHOST_DRILL_ACK`, dùng **đúng ID đã lưu** sau khi đối chiếu với Chairman. Phải thấy `RETRY_OK` và giữ nguyên thời điểm diễn tập trên máy chủ.

```bash
{
# Mac mini
read -rp 'Mã lần diễn tập cần gửi lại? ' RUN_ID </dev/tty
python3 -IB "$HOME/.libetech-pull/release/deploy/macos/offhost_mac.py" retry "$RUN_ID"
}
```

3. **Mac mini.** `OFFHOST_DOCKER_ENDPOINT` hoặc `IMAGE_PIN` yêu cầu kiểm lại mục 10.4. `AGE_PIN`, `IDENTITY`, `DECRYPT`, `RESTORE` và `RESTORE_RECEIPT` phải dừng và kiểm nguồn. `CANCELLED` hoặc `CLEANUP_UNVERIFIED` yêu cầu kiểm bằng Docker cục bộ trước khi làm lại. Không nhập lại khóa để thử khi chưa xác nhận môi trường. Timeout và tín hiệu hủy có thể bắt được đi qua bước dọn cưỡng bức và kiểm lại. Mất điện, SIGKILL hoặc daemon không phản hồi cần đối chiếu riêng. Chỉ dọn đúng container của lần thử đã xác định, không dùng prune toàn máy. Kết quả đúng là không còn tên đó.

```bash
{
SOCK="$HOME/.docker/run/docker.sock"
docker --host "unix://$SOCK" ps -a --filter name=oq72-drill- --format '{{.Names}}'
read -rp 'Tên chính xác của container diễn tập bị ngắt, đã kiểm? ' C </dev/tty
[[ "$C" =~ ^oq72-drill-[0-9a-f]{32}$ ]]
docker --host "unix://$SOCK" rm -f -v "$C"
left="$(docker --host "unix://$SOCK" ps -a --filter "name=^/$C$" --format '{{.Names}}')"
test -z "$left"
}
```

4. **Giới hạn tin cậy, Chairman và vận hành.** Thẻ xanh chỉ đáng tin khi khóa SSH riêng của Mac chưa lộ và máy chủ còn đáng tin. Theo D4/D7, ACK không có chữ ký độc lập. Ai giữ khóa kéo có thể xác nhận giả. Khóa công khai age không xác thực nguồn dump. Restore dùng superuser PostgreSQL bên trong vùng thử. Dump bị làm giả có thể giả kết quả bên trong container. Dừng nếu nghi nguồn không sạch. D7 giao script gọi `age -d -i` khi Chairman trực tiếp gắn khóa để bản rõ đi qua pipe vào tmpfs, không lưu tệp rõ trên Mac. Container tắt mạng, không gắn khóa hay kho bản mã, giới hạn RAM, swap, PID và đầu ra. Kiểm cả chính sách swap của máy ảo trước khi cho phép dữ liệu thật.

5. **Thu hồi khi nghi lộ khóa, chỉ sau khi được phép.** Mac ngừng LaunchAgent. Máy chủ dừng lịch ngoài máy, vô hiệu hóa cờ và bỏ đúng dòng khóa kéo sau khi khớp vân tay. Giữ 7 bản V4, tất cả biên nhận và bản mã. Nếu dịch vụ xuất đang chạy, đợi hoàn thành và kiểm trạng thái trước khi thay khóa. Dừng nếu không xác định được đúng một dòng, không sửa các mục khác. Giữ khóa giải mã tương ứng các kỳ cũ.

```bash
# Mac mini
launchctl bootout "gui/$(id -u)/com.liberico.libetech-offhost-pull"
```

```bash
{
# Máy chủ, lấy lại vân tay SSH từ biên bản cấp khóa
B="$HOME/.local/share/libetech-ai-os"
systemctl --user disable --now libetech-ai-os-offhost.timer
read -rp 'Vân tay SHA256 khóa kéo đã xác minh cần thu hồi? ' PULL_FP </dev/tty
python3 - "$B" "$PULL_FP" <<'PY'
from pathlib import Path
import sys,os,base64,hashlib
b=Path(sys.argv[1])
auth=Path.home()/'.ssh/authorized_keys'
cfg=b/'config/backup.env'
assert not auth.is_symlink() and not cfg.is_symlink()
prefix=('restrict,command="'+str(b)+'/app/scripts/offhost-serve.sh" ssh-ed25519 ').encode()
raw=auth.read_bytes()
lines=[x for x in raw.splitlines(keepends=True) if x.startswith(prefix)]
assert len(lines)==1
key=base64.b64decode(lines[0][len(prefix):].split()[0],validate=True)
fp='SHA256:'+base64.b64encode(hashlib.sha256(key).digest()).decode().rstrip('=')
assert fp==sys.argv[2]
data=cfg.read_bytes()
flag=b'LIBETECH_OFFHOST_ENABLED=1\n'
assert data.splitlines(keepends=True).count(flag)==1
for target,content in [(auth,raw.replace(lines[0],b'')),(cfg,data.replace(flag,b'LIBETECH_OFFHOST_ENABLED=0\n'))]:
    tmp=target.with_name(target.name+'.revoke')
    with tmp.open('xb') as f:
        os.fchmod(f.fileno(),0o600)
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,target)
PY
systemctl --user list-timers 'libetech-ai-os-backup*'
}
```

Kiểm lại hai lịch V4, cô lập bằng chứng đáng ngờ và đối chiếu biên nhận hai phía. Không tái sử dụng khóa bị nghi lộ.
