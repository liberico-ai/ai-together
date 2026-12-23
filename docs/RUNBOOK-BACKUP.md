# Runbook — V4 «Sao lưu & Phục hồi thử định kỳ» (0.9.8)

Version 1.3 · 18/12/2026 · phạm vi: GIAO VIỆC 11 · lát V4 («sao lưu»; bổ sung mã lỗi `*-ERR-FLOCK-BIN` và `*-ERR-LOCK-FILE` ở §8)

**Trạng thái.** V4 cục bộ đã nghiệm thu trên `d1-ai1`. Giữ nguyên `scripts/backup-db.sh`, `scripts/verify-backup.sh` và bốn unit sao lưu, phục hồi. Các bước thiết lập ban đầu ở §0–8 chỉ áp dụng cho lần cài mới. Phần kéo bản sao ngoài máy ở §9–12 mặc định **tắt**, chờ duyệt bật riêng.

> **Giới hạn quan trọng (xem `docs/OPEN-QUESTIONS.md` OQ-72):** Lát V4 chỉ lưu bản sao tại đĩa cục bộ trên `d1-ai1` (`/home/iptech/.local/share/libetech-ai-os/backups`). **Chưa có bản sao ngoài máy (off-host).** Nếu hỏng ổ đĩa hoặc mất máy chủ `d1-ai1`, cả CSDL đang chạy lẫn các bản sao lưu cục bộ trên cùng đĩa sẽ mất cùng lúc. OQ-72 quy định cách kéo nguyên dump V4 ở mục 9–12. Chỉ nghiệm thu ngoài máy sau khi có đủ biên nhận thật.

## 0 · Số đo BẮT BUỘC phải lấy trước khi bật trên `d1-ai1`

Theo đo đạc 03/12/2026 trên `d1-ai1`, cụm PostgreSQL chạy bằng `systemd --user` (`libetech-os-postgres.service` dưới `iptech`), nhưng **chưa có số đo dung lượng đĩa trống và kích thước CSDL**. Trước khi bật hai timer sao lưu, Codex bắt buộc đo tại chỗ trên `d1-ai1`:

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

Mở `/ops/status` (Codex dùng phiên có quyền đọc) và xác nhận thẻ **«Sao lưu gần nhất»**:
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

<a id="oq72"></a>
## 9 · OQ-72 · Chuẩn bị khi hai phía còn tắt

Theo [OQ-72](OPEN-QUESTIONS.md), Chairman tạo tài khoản chuẩn chuyên dụng trên Mac mini và duyệt bật sau khi kiểm điều kiện. Codex thực hiện phần máy chủ và Mac mini bằng tài khoản được giao. Không dùng tài khoản chung, thư mục đồng bộ hoặc ổ ngoài. Không cần máy hay ổ giữ khóa riêng. Chỉ dùng khóa SSH giới hạn lệnh cho đường kéo.

**FA #1.** Dump V4 giữ nguyên byte, gồm phần ghi chú IBS HI đã che ở `analytics.tech_source_notes_held`. Người đọc được tệp có thể đọc dữ liệu. SSH bảo vệ đường truyền. FileVault bảo vệ ổ khi khóa, không ngăn người có quyền đọc sau đăng nhập. Bắt buộc xác nhận đúng máy đích, tài khoản, dung lượng và phiên bản đã duyệt ở cả hai phía trước khi mở quyền. Dừng nếu không bảo đảm các điều kiện này. Giữ riêng mọi bản lưu cũ.

Dùng Bash tương tác riêng từng máy, cùng phiên cho các bước liên tiếp. Dán từng khối đầy đủ cả dấu ngoặc rồi **đợi lời nhắc**. Lệnh `read` lấy giá trị từ `/dev/tty`. Không dán câu trả lời cùng lệnh. Không in bí mật hoặc toàn bộ tệp cấu hình. Nếu phiên dừng, kiểm những gì đã tạo trước khi tiếp tục.

**Codex trên máy chủ Linux.** Dùng tài khoản dịch vụ V4. Lịch V4 02:30 UTC phải nằm trước giờ xuất 09:45 Việt Nam. Kiểm đồng hồ, quyền và phiên bản trong cây ứng dụng đã duyệt.

```bash
{
set -euo pipefail
umask 077
B="$HOME/.local/share/libetech-ai-os"
uname -sm
timedatectl show -p Timezone --value | grep -Ex 'UTC|Etc/UTC'
test "$(date +%z)" = +0000
test "$(timedatectl show -p NTPSynchronized --value)" = yes
python3 -IB -c 'import sys;assert sys.version_info>=(3,9)'
test -x "$B/app/scripts/offhost-publish.sh"
df -h "$B"
test -x "$B/app/scripts/offhost-serve.sh"
test -f "$B/app/deploy/offhost-policy.json"
test -f "$B/config/backup.env"
test "$(stat -c %a "$B/config/backup.env")" = 600
test "$(stat -c %a "$B/backups")" = 700
date -u
systemctl --user list-timers 'libetech-ai-os-backup*'
}
```

**Codex trên Mac mini.** Dùng tài khoản chuẩn do Chairman tạo. Đặt thư mục phát hành đã kiểm SHA-256 tại `$HOME/oq72-release`, gồm scripts, migrations và deploy đúng commit như máy chủ. Kiểm giờ Việt Nam, dung lượng, trạng thái ngủ, FileVault và ổ chứa kho. Cờ chưa bật, chưa nạp lịch.

```bash
{
set -euo pipefail
umask 077
R="$HOME/.libetech-pull"
L=com.liberico.libetech-offhost-pull
uname -sm
test "$(id -u)" != 0
if id -Gn | tr ' ' '\n' | grep -qx admin; then exit 1; fi
test "$(/usr/bin/fdesetup status)" = 'FileVault is On.'
test "$(stat -f %d "$HOME")" = "$(stat -f %d /System/Volumes/Data)"
pmset -g
test "$(date +%z)" = +0700
df -h "$HOME"
python3 -c 'import sys;assert sys.version_info>=(3,9)'
test ! -L "$R"
test ! -e "$R"
install -d -m 700 "$R" "$R/archives" "$R/logs"
cp -R "$HOME/oq72-release" "$R/release"
test -f "$R/release/deploy/offhost-policy.json"
test -f "$R/release/deploy/macos/offhost-drill.sh"
test -f "$R/release/deploy/macos/offhost_sender.py"
test -f "$R/release/deploy/macos/offhost_mac.py"
}
```

**Giới hạn bản sao trên Mac mini.** Trước khi cấp quyền kéo, loại cả kho và thư mục chứa dump khỏi Time Machine. Dùng loại trừ gắn với thư mục để các thư mục tạm và cô lập mới nằm trong phạm vi này. Với kho đã có vật chứng, kiểm từng thư mục cô lập. Chỉ chạy trên máy đã duyệt, sau khi kiểm đúng chủ và đường dẫn, dừng nếu có liên kết hoặc thiếu quyền.

```bash
{
set -euo pipefail
test "$R" = "$HOME/.libetech-pull"
test "$(cd "$R/archives" && pwd -P)" = "$R/archives"
for dir in "$R" "$R/archives" "$R"/archives/.quarantine-*; do
  test ! -L "$dir"
  if [ ! -e "$dir" ] && [ "$dir" = "$R/archives/.quarantine-*" ]; then continue; fi
  test -d "$dir"
  test "$(stat -f %u:%Lp "$dir")" = "$(id -u):700"
  /usr/bin/tmutil addexclusion "$dir"
  answer="$(/usr/bin/tmutil isexcluded "$dir")"
  printf '%s\n' "$answer"
  [[ "$answer" =~ ^\[Excluded\][[:blank:]]+"$dir"$ ]] || exit 1
done
}
```

Mỗi đường dẫn phải hiện đúng một dòng `[Excluded]`. Kiểm riêng cấu hình iCloud Drive, Google Drive, Dropbox, OneDrive, các công cụ đồng bộ, lịch sao lưu và tác vụ tùy chỉnh của máy, kể cả tác vụ sao lưu toàn bộ thư mục nhà. Xác minh chúng không lấy `$R` hay bất cứ thư mục con nào. Ghi người kiểm, giờ, đường dẫn và kết quả vào biên bản nội bộ. Nếu từng có bản nằm ngoài phạm vi, dừng và báo Chairman. Lệnh loại trừ không thu hồi bản đã sao chép.

Mỗi lượt chạy kiểm FileVault, vị trí kho, dấu xác nhận `localOnlyStore` gắn với đường dẫn và inode của kho, cùng kết quả `tmutil isexcluded` trên cả hai thư mục và từng bản cô lập. Máy không thể tự phát hiện mọi tác vụ đồng bộ tùy chỉnh. Khi đổi kho hoặc chính sách đồng bộ, dừng lịch trước, kiểm lại và ghi nhận lại với Chairman trước khi bật.

## 10 · Ghép đường kéo, ghim máy chủ và image

1. **Codex trên Mac mini.** Tạo khóa SSH riêng cho launchd. Giữ khóa riêng tại chỗ. Chuyển duy nhất `pull_identity.pub` qua kênh nội bộ đã xác minh, đặt tại `$HOME/oq72-inbox/pull_identity.pub` của tài khoản dịch vụ. Ghi vân tay ở máy gửi để đối chiếu độc lập.

```bash
test ! -e "$R/pull_identity"
ssh-keygen -q -t ed25519 -N '' -C oq72-v4 -f "$R/pull_identity"
chmod 600 "$R/pull_identity"
test "$(stat -f %Lp "$R/pull_identity")" = 600
ssh-keygen -lf "$R/pull_identity.pub" -E sha256
```

2. **Codex trên máy chủ.** Kiểm sshd hỗ trợ `restrict`, không cho ghi đè HOME, biến khởi động shell hay lệnh. Kiểm `Banner`, đối chiếu vân tay qua kênh riêng, cấp đúng một dòng giới hạn. Cấm khóa dùng chung hoặc quyền shell cho khóa kéo. Cờ vẫn tắt.

```bash
{
P="$HOME/oq72-inbox"
test -f "$P/pull_identity.pub" && test ! -L "$P/pull_identity.pub"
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

3. **Mac mini.** Dùng tuyến SSH và cổng Codex đã đối chiếu. Pin vân tay khóa máy chủ lấy từ console máy chủ ở bước 2. `ssh-keyscan` chỉ thu bản ứng viên. Không chấp nhận lần đầu tự động. Tệp đích chỉ chứa alias `oq72-v4`, thuật toán và khóa đã kiểm. Dừng nếu nhiều khóa khác nhau hoặc không khớp.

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

5. **Mac mini.** Ghim ID image và thông số đích vào tệp riêng. Đặt trần kho 64 GiB, dự trữ 20 GiB. Giữ lịch ở trạng thái chưa nạp. Kiểm đường dẫn log tuyệt đối thuộc tài khoản hiện tại. Dừng nếu plist sai, còn chỗ giữ đường dẫn mẫu hoặc quyền sai.

```bash
python3 - "$R" "$HOST" "$PORT" "$ACCOUNT" "$IMAGE" <<'PY'
import json,sys,re
from pathlib import Path
r,host,port,user,image=sys.argv[1:]
assert re.fullmatch('sha256:[a-f0-9]{64}',image)
assert re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}',host) and 0<int(port)<65536
assert re.fullmatch('[a-z_][a-z0-9_-]{0,31}',user)
with (Path(r)/'config.json').open('x') as f:
    json.dump(dict(enabled=False,host=host,port=int(port),user=user,image=image,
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

6. **Codex trên máy chủ, chỉ sau khi Chairman duyệt bật.** Xác nhận V4 hợp lệ và Mac sẵn sàng. Cài hai unit riêng, ghi duy nhất cờ xuất bản vào cấu hình và giữ nguyên các dòng V4. Dừng nếu kho đã có dữ liệu, đã bật, có cờ trùng hoặc xung đột bản sao. Kiểm 09:45 giờ Việt Nam và hai lịch V4 không đổi.

```bash
test "$(date +%z)" = +0000
test "$(timedatectl show -p NTPSynchronized --value)" = yes
test ! -L "$B/backups-offhost"
install -d -m 700 "$B/backups-offhost" "$HOME/.config/systemd/user"
test -z "$(ls -A "$B/backups-offhost")"
for unit in service timer; do
  install -m 600 "$B/app/deploy/libetech-ai-os-offhost.$unit" "$HOME/.config/systemd/user/"
done
python3 -IB - "$B/config/backup.env" <<'PY'
import sys,os,re
from pathlib import Path
p=Path(sys.argv[1])
assert not p.is_symlink() and p.is_file()
raw=p.read_bytes()
keys=['LIBETECH_OFFHOST_ENABLED']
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
    for key,value in zip(keys,['1']):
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

1. **Máy chủ, sau lượt 09:45.** Đối chiếu giờ kết thúc với lượt V4 cùng ngày. Cần `Result=success`, mã 0, dump mới có đủ metadata và SHA khớp. Nếu V4 bận, bộ xuất thử tối đa ba lần cách nhau năm phút. Dừng nếu thấy bản quá hạn, lỗi xuất hoặc cảnh báo dọn. Không khởi động tay V4.

```bash
systemctl --user show libetech-ai-os-offhost.service -p Result -p ExecMainStatus -p ExecMainExitTimestamp
journalctl --user -u libetech-ai-os-offhost.service --since today --no-pager -o cat | grep '^OFFHOST_' || true
cd "$B/backups-offhost"
latest="$(ls -1t libetech-ai-os-*.dump | head -1)"
test -s "$latest.meta.json"
sha256sum -c "$latest.sha256"
cmp "$latest" "$B/backups/$latest"
cmp "$latest.sha256" "$B/backups/$latest.sha256"
```

2. **Mac mini.** Sau khi bước 1 đạt và được duyệt bật, nạp LaunchAgent. Lượt `RunAtLoad` chạy ngay. Lịch cố định 10:00, 10:20, 10:40 theo giờ Mac. Khi thức dậy các mốc lỡ có thể gộp lại. Lỗi kết nối lúc lấy danh sách được thử lại hai lần, cách 30 giây. FileVault chưa mở hoặc chưa đăng nhập có thể làm lỡ lịch. Phải thấy `PULL_OK` với số dương, mã thoát 0, không có lỗi mới. Dừng nếu chỉ có `PULL_OK 0` hoặc mã lỗi. Không nạp hai lần.

```bash
read -rp 'Đã ghi biên bản loại trừ Time Machine và toàn bộ đồng bộ ở §9 cho đúng kho? Nhập LOCAL-ONLY để xác nhận. ' LOCAL_CHECK </dev/tty
test "$LOCAL_CHECK" = LOCAL-ONLY || exit 1
python3 - "$R/config.json" <<'PY'
import json,sys,os
from pathlib import Path
p=Path(sys.argv[1])
data=json.loads(p.read_text())
assert data['enabled'] is False
store=p.parent/'archives'
assert store.is_dir() and store.resolve(strict=True)==store==Path.home()/'.libetech-pull'/'archives'
data['localOnlyStore']=f"{store}:{store.stat().st_ino}"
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
match=re.fullmatch(r'libetech-ai-os-(\d{8}T\d{6}Z)(?:-(?:0[1-9]|[1-9]\d))?\.dump',n)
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
read -rp 'Tên dump từ ACK? ' NAME </dev/tty
read -rp 'SHA-256 dump từ ACK? ' EXPECTED </dev/tty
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

4. **Codex trên Mac mini.** Diễn tập bản ngày 1 hằng tháng, cách nhau tối đa 35 ngày. Nếu dùng bản khác, đối chiếu ACK riêng theo 11.3. Chạy với tên dump vừa kiểm. Luồng vào Docker PG16 cục bộ phải khớp SHA gốc trước khi nạp. Container tắt mạng, ghi vào tmpfs, chạy V4, kiểm 81 bảng và 0 CSDL tạm trước khi trả thành công. Cần `DRILL_OK`, khớp biên nhận hai phía và không còn container cùng lượt.

**Nhật ký bên gửi.** Sau khi được duyệt và đối chiếu `NAME`, `EXPECTED` ở bước 3, chạy lệnh sau trên Mac mini. Dùng cùng phiên bản `offhost_sender.py`, `offhost_mac.py` và `offhost-drill.sh`. Không gọi riêng lệnh diễn tập. Giữ tệp `$R/logs/drill-sender.jsonl` (0600) trong thư mục `logs` (0700 theo §9), ngoài vùng dọn bản sao và độc lập với máy chủ.

```bash
python3 -IB "$R/release/deploy/macos/offhost_sender.py" drill "$NAME" "$EXPECTED"
```

**Ba bước xác nhận cho cùng một lượt (#95).** Dùng đồng bộ trình gửi, trình diễn tập, máy nhận, bộ quan sát và web cùng phiên bản. Không tự gửi các lệnh giao thức.

1. Lệnh khóa nhật ký và đồng bộ dấu chờ `$R/drill-sender.pending`. Mã `attempt` là SHA-256 của dấu chờ. Máy nhận phải ghi lượt mới vào `offhost-session.json` và trả OK cho `begin-drill` trước khi diễn tập. Từ lần quan sát tiếp theo, lượt xanh cũ hết hiệu lực. Nếu yêu cầu chưa tới máy nhận, diễn tập chưa chạy và dashboard chỉ biết trạng thái cũ.
2. `ack-drill` ghi kết quả phục hồi tạm thời. Bên gửi kiểm bản riêng, con trỏ và Docker rồi ghi nối một dòng, đồng bộ tệp và thư mục, đọc lại, lưu bền vững bản xác nhận `$R/drill-sender.<attempt>.committed` rồi mới bỏ dấu chờ. Giữ nguyên mọi tệp đối chiếu. Nếu cả hai tên còn tồn tại, dấu chờ vẫn chặn. Khi đối soát đúng mã băm, lệnh giữ bản chưa hoàn tất với đuôi `.interrupted`.
3. Chỉ khi kết quả đạt, Docker `CLEAR` và đã đồng bộ việc bỏ dấu chờ, bên gửi mới gửi `confirm-drill`. Máy nhận khớp lượt đang chờ với ACK tải, bản riêng và con trỏ mới nhất rồi lưu số bảng, `CLEAR` và `journalSha256`. Đây là SHA-256 của phần nhật ký từ đầu đến hết dòng của lượt này, gồm LF. Máy nhận lưu lời xác nhận của bên gửi. Người vận hành kiểm độc lập mã băm ở bước 5.

- **Chỉ sang bước 5** khi lệnh thoát 0, có đủ `DRILL_LOGGED`, `DRILL_CONFIRMED <runId> <journalSha256>`, `READY_FOR_STEP_5 <attempt>`, `DRILL_OK`, không còn dấu chờ và SHA-256 của tệp `.committed` khớp `attempt` của dòng mới. Đối chiếu `runId`, `verifiedAt` (UTC), `passed`, `matchedTables` và `sha256` với bản riêng. `CHECK_COMMIT` trên dòng nhật ký cần đủ các xác nhận trên. Không dùng dòng cũ làm biên nhận cho lượt mới.
- **Dừng** khi thấy `STOP`, thiếu dấu xác nhận hoặc có bất kỳ mã lỗi nào. `passed` phản ánh phục hồi cục bộ, `MATCH` chỉ cho biết bản riêng khớp con trỏ. Tệp `.committed` cũng có thể đi kèm kết quả trượt. `LEFTOVER` hoặc `DOCKER_ERROR` buộc dừng theo §12 bước 3.
- **Trượt hoặc thiếu ACK.** Khi `passed=false`, máy gửi ghi `matchedTables=0`. Kiểm cục bộ đạt nhưng gửi ACK lỗi vẫn giữ `passed=true` và mã thoát khác 0. Đối soát theo §12 trước khi gửi lại.
- **Thiếu chứng cứ.** Với `INCOMPLETE`, trường chưa xác minh là `null`, `expectedSha256` chỉ là SHA dự kiến. Ghi nhận khoảng trống, giữ nguyên bằng chứng và báo người vận hành. Không chạy bù.

**Khôi phục khả năng ghi nhật ký trên Mac mini**

| Mã dừng | Xử lý |
|---|---|
| `DRILL_BEGIN_UNVERIFIED` | Chưa xác minh được máy nhận đã ghi lượt chờ. Chưa chạy diễn tập. Giữ dấu chờ, đối chiếu hai phía trước khi đối soát. |
| `DRILL_CONFIRM_UNVERIFIED` | Dừng tại bước xác nhận cuối. Nếu xác nhận chưa đến, máy nhận vẫn chờ. Nếu chỉ mất phản hồi sau khi máy nhận đã lưu, thẻ có thể xanh nhưng lệnh bên gửi vẫn dừng. Kiểm bằng chứng hai phía, ghi sự cố và xin duyệt lượt mới. Không phát lại xác nhận bằng tay. |
| `DRILL_LOG_BUSY` | Lượt khác đang giữ khóa. Lượt đến sau chưa diễn tập và không ghi thêm dòng. Đợi lượt đầu kết thúc, kiểm biên nhận của nó. Không xóa tệp để lấy khóa hoặc tự chạy bù. |
| `DRILL_LOG_PENDING` | Lượt trước chưa được xác nhận. Lệnh mới dừng trước diễn tập. Cấm gửi lại, xóa hoặc đổi tên dấu chờ bằng tay. |
| `DRILL_LOG_MISMATCH` | Mã băm hoặc phần lịch sử không khớp, thiếu hay trùng tệp xác nhận lượt trước. Dừng và kiểm lại đúng hồ sơ đã duyệt. |
| `DRILL_LOG_UNSAFE` | Không mở hoặc không xác minh được đường dẫn, chủ sở hữu, loại tệp hay quyền. Kiểm từng thành phần theo §9. Nếu có liên kết, sai chủ hoặc nhiều tên cùng trỏ tới tệp, dừng và chuyển vận hành, không đi theo liên kết. |
| `DRILL_LOG_DAMAGED` | Dòng bị cụt, lỗi JSON hoặc thiếu trường. Giữ nguyên cả phần hỏng. Không cắt dòng, xóa tệp hoặc tạo nhật ký trắng. |
| `DRILL_LOG_IO` | Lỗi đọc, ghi hoặc đồng bộ đĩa. Có thể đã ghi một phần hoặc cả dòng. Giữ nguyên dấu chờ dù dòng cuối có vẻ đầy đủ. Kiểm dung lượng, tình trạng đĩa và dấu vết lượt vừa chạy trước khi xử lý. |

Với các lỗi ngoài trường hợp bận, dừng mọi lượt mới và xác minh không còn tiến trình giữ khóa. Người vận hành ghi biên bản, giữ bản sao nguyên byte của nhật ký, dấu chờ và bằng chứng liên quan trong kho hạn chế truy cập. Kiểm đúng chủ, quyền và loại tệp, không theo liên kết. Đối chiếu SHA-256 trước khi sửa. Chỉ xử lý sau khi được duyệt.

- **Chỉ sai quyền.** Xác minh đúng chủ, đường dẫn thật, tệp thường một liên kết rồi khôi phục thư mục 0700 và tệp 0600. Kiểm lại SHA-256 không đổi.
- **Hỏng nội dung.** Chuẩn bị tệp mới 0600 cùng thư mục từ bản sao tốt đã xác minh. Giữ nguyên byte và thứ tự mọi dòng hợp lệ, đối chiếu từng lượt với bản riêng và ACK theo §12. Ghi phần thiếu vào biên bản. Không suy diễn kết quả từ lần đạt cũ. Nếu chưa đối chiếu đủ, dừng và báo người phụ trách. Chỉ thay tệp hỏng bằng thao tác đổi tên nguyên tử sau khi kiểm từng dòng JSON, dấu xuống dòng cuối, quyền và số lượt. Giữ bản gốc và mã băm trong hồ sơ sự cố.
- **Lỗi đĩa.** Kiểm lại khả năng ghi và đồng bộ bằng tệp thử riêng. Nếu có dòng hỏng, áp dụng bước trên. Chỉ tiếp tục ở lượt được duyệt tiếp theo.

**Đối soát để mở chặn.** Chỉ thực hiện khi có dấu chờ. Sau khi xử lý lỗi đĩa, so `priorBytes` và `priorSha256` trong dấu chờ với phần đầu nhật ký. Đối chiếu phần còn lại với bản riêng, con trỏ và ACK theo §12. Ghi cả phần thiếu nếu bị ngắt trước khi tạo biên nhận. Nếu dòng cuối bị cụt, giữ nguyên bản gốc ở kho sự cố, chỉ phục hồi phần lịch sử hoàn chỉnh đã xác minh như trên. Không tự tạo dòng đạt.

Sau khi người phụ trách duyệt đúng hai SHA-256 trong biên bản (dấu chờ và nhật ký đã kiểm), nhập lại hai giá trị đó. Không lấy tự động từ tệp đang lỗi. Lệnh chỉ đối soát cục bộ, giữ lịch sử và không gửi ACK.

```bash
{
read -rp 'SHA-256 dấu chờ đã duyệt? ' INTENT_SHA </dev/tty
read -rp 'SHA-256 nhật ký đã đối chiếu? ' LOG_SHA </dev/tty
python3 -IB "$R/release/deploy/macos/offhost_sender.py" reconcile "$INTENT_SHA" "$LOG_SHA"
}
```

Chỉ khi có `DRILL_LOG_RECONCILED` kèm hai SHA khớp, giữ tệp `$R/drill-sender.<attempt>.reconciled` cùng biên bản. Lượt cũ vẫn chưa đạt nghiệm thu, không được sang bước 5 hoặc dùng lại ID đó. Lượt mới phải được duyệt riêng. Nếu không đọc đủ lịch sử hoặc lệnh lỗi, tiếp tục dừng và chuyển người phụ trách.

**Kiểm hồi quy trong bản sao repo.** Chạy `python3 -IB tests/test_offhost_runbook.py -v` với dữ liệu giả. Khi lượt đầu đang kiểm Docker, cả lệnh diễn tập thứ hai và lệnh đối soát phải dừng với `DRILL_LOG_BUSY`. Sau lỗi ghi hoặc đồng bộ, tiến trình mới phải dừng trước khi tạo biên nhận và giữ nguyên nhật ký. Sau đối soát, chỉ lượt mới được ghi thêm một dòng. Kiểm thêm `tests/offhost-server.test.tsx` trên dữ liệu giả để đối chiếu cả thẻ và trạng thái tổng khi ngắt giữa các bước. Không chạy thử đồng thời trên kho thật.

5. **Máy chủ và trình duyệt vận hành.** Đối chiếu ID, giờ diễn tập, SHA và số bảng. Ngay sau bước 4, khi chưa có dòng mới, chạy `shasum -a 256 "$R/logs/drill-sender.jsonl"` ở bên gửi và so với `DRILL_CONFIRMED`. Nếu đã ghi thêm dòng, chỉ băm phần đến hết LF của đúng lượt trên bản sao đối soát. Nhập ba giá trị đã kiểm từ bên gửi vào lệnh trên máy nhận. Cần 81 bảng ở phiên bản này, 0 CSDL tạm trong container và ACK diễn tập khớp. Số bảng dùng chung nằm trong `deploy/offhost-policy.json`, đối chiếu lại bằng biên nhận V4 của đúng schema khi có migration. Dừng nếu lệch.

```bash
{
read -rp 'attempt? ' ATTEMPT </dev/tty
read -rp 'runId? ' RUN_ID </dev/tty
read -rp 'SHA-256 nhật ký đã kiểm? ' JOURNAL_SHA </dev/tty
python3 -IB - "$B/backups-offhost" "$ATTEMPT" "$RUN_ID" "$JOURNAL_SHA" <<'PY'
import json,sys,re
from pathlib import Path
d=Path(sys.argv[1])
r=json.loads((d/'offhost-drill.json').read_text())
m=json.loads((d/'offhost-session.json').read_text())
assert all(re.fullmatch('[0-9a-f]{64}',v) for v in (sys.argv[2],sys.argv[4]))
assert m['attempt']==sys.argv[2] and m['runId']==sys.argv[3] and m['journalSha256']==sys.argv[4]
assert m['containerCheck']=='CLEAR' and all(m[k]==r[k] for k in ('attempt','runId','name','sha256','matchedTables'))
assert r==json.loads((d/('drill-'+r['runId']+'.json')).read_text())
assert r["matchedTables"]==81 and r['passed'] and r['drillSha256']==r['sha256']==json.loads((d/(r['name']+'.ack.json')).read_text())['sha256']
print(r['runId'],r['matchedTables'],r['verifiedAt'],r['drillReceivedAt'])
PY
}
```

Trên `/ops/status`, chờ bản quan sát mới và kiểm cả thẻ lẫn trạng thái tổng. Khi đã nhận lượt mới hoặc chỉ có ACK đạt kiểu cũ mà thiếu xác nhận cuối, cả hai phải hiện chờ hoặc lỗi. Nhãn «Chờ xác nhận từ bên gửi» không được tính đạt. V4 giữ màu riêng. Dòng ngoài máy hiện «Chưa bật» hoặc «Chưa đo» khi thiếu bằng chứng. Tuổi dump gốc trên 26 giờ, SHA sai, diễn tập hỏng hay quá 35 ngày làm dòng ngoài máy và tổng thể đỏ. Khi thẻ đỏ, phân biệt «Bản sao hoặc SHA không khớp», «Diễn tập chưa đạt», «Lỗi biên nhận» và «Quá hạn sao lưu hoặc diễn tập». Kiểm ca lỗi trong lab. Khi schema đổi, fixture PostgreSQL 16 đối chiếu số bảng từ các migration với chính sách, loại public.schema_migrations. Chỉ sửa số đã ghim trong deploy/offhost-policy.json sau khi xác minh số bảng từ một lần phục hồi độc lập. Chỉ đóng OQ-72 sau **hai lượt tự kéo liên tiếp đúng hạn trên hai dump khác nhau**, có ACK, diễn tập thật trên Mac đạt và kiểm cả xanh lẫn đỏ. Lượt cài, ACK lặp và dữ liệu giả không đủ để đóng.

## 12 · Giới hạn, sự cố và thu hồi

1. **Mac mini.** Đọc hai log và dung lượng trước mọi can thiệp. Chỉ tự xử lý khi đích, vân tay và dung lượng đúng. Danh sách tối đa 32 mục, 512 MiB mỗi bản, 2.048 MiB tải mới mỗi lượt. Danh sách lớn vẫn được đọc. Ưu tiên bản mới nhất khi vượt hạn mức, tính cả GET lỗi vào số byte dự trù, không tính lại bản đã lưu khi kiểm và ACK lại. Khi thấy `PULL_PENDING N`, còn N bản chờ. `OFFHOST_TRANSFER_PENDING` hoặc mã lỗi đầu tiên kết thúc lượt với mã khác 0, chưa dọn. Lượt sau ưu tiên phần chờ còn có trong danh sách, dùng `transfer-next` làm gợi ý thứ tự. Không dùng gợi ý đó để chọn đường dẫn. Hết cửa sổ 72 giờ thì báo thiếu bản. Mỗi ngày dữ liệu Việt Nam tối đa hai bản, kể cả lượt trước và bản cô lập. Mac kiểm trần toàn kho và mức dự trữ trước khi tải. `OFFHOST_CAPACITY` buộc dừng, không xóa bản cũ lấy chỗ. `OFFHOST_LOCAL_PAIR` báo mục hỏng hoặc xung đột. Kiểm `.quarantine-*`, giữ nguyên bằng chứng. Lượt sau được tải lại khi còn chỗ và còn suất thứ hai của ngày. Một cặp cục bộ hợp lệ có SHA khác vẫn buộc dừng mục đó.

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

**Bản cô lập.** `.quarantine-*` có thể chứa dump đọc được. Khi cùng bản hỏng lần nữa, giữ nguyên bản đầu và thêm hậu tố ngẫu nhiên vào tên bản sau. Cả hai tính vào giới hạn ngày và dung lượng. Chúng nằm ngoài lịch dọn tự động 30/8/12. Người vận hành lập biên bản ngay khi phát hiện, ghi tên, thời điểm, quyền, SHA nếu đọc an toàn, nguyên nhân và người giữ. Giữ tại chỗ tối đa 30 ngày trước khi rà soát bắt buộc. Chỉ dọn tay đúng thư mục sau khi đã đối chiếu bản thay thế có SHA khớp và diễn tập đạt, hết nhu cầu điều tra và có duyệt riêng của Chairman. Ghi kết quả vào biên bản. Nếu chưa đủ điều kiện, báo Chairman để ấn định người giữ và ngày xét lại. Không xóa theo mẫu tên hoặc để giải phóng dung lượng.

**Lỗi biên nhận.** Nếu không đọc đủ thư mục `drills`, ngừng dọn và kiểm quyền, đĩa, biên nhận riêng. Nếu con trỏ diễn tập và lần mới nhất không khớp, giờ trùng, hoặc mất tệp riêng, thẻ báo lỗi. Giữ chứng cứ và đối chiếu đúng lần. Không gửi lại kết quả cũ để thay lần mới hơn.

2. **Máy chủ và Mac mini.** `OFFHOST_LIST_INCOMPLETE` báo máy chủ bỏ qua bản thiếu hoặc hỏng. Kiểm tình trạng xuất bản và metadata tại máy chủ, giữ nguyên bằng chứng. Mac xử lý tiếp các bản hợp lệ khi có lỗi từng mục, ghi ACK sau khi kiểm đĩa, báo mã lỗi đầu tiên khi kết thúc và bỏ qua dọn khi lượt kéo lỗi. Khi `OFFHOST_LIST`, `GET`, `CHECKSUM`, `ACK`, kiểm tuyến, vân tay đã duyệt, quyền 0600/0700 và biên nhận. Máy chủ nhận sáu dạng `list`, `get NAME`, `ack NAME SHA256`, `begin-drill NAME SHA256 START_US ATTEMPT`, `ack-drill NAME SHA256 COUNT true|false RUN_ID [ATTEMPT]`, `confirm-drill NAME SHA256 COUNT RUN_ID ATTEMPT JOURNAL_SHA256 CLEAR`. Máy chủ và Mac mini phải cùng commit đã duyệt cho giao thức dump V4 nguyên byte. Đối chiếu SHA hai phía trước khi bật. Dừng nếu còn thành phần dùng định dạng cũ. SHA lấy từ biên nhận lúc diễn tập. Máy chủ so với ACK tải trước khi ghi, từ chối thiếu hoặc lệch SHA. Không dùng lại biên nhận máy chủ thiếu trường `drillSha256` để nghiệm thu. Hết 72 giờ máy chủ từ chối truyền, dọn khi bộ xuất chạy. `OFFHOST_PRUNE_INCOMPLETE` cần kiểm tồn dư riêng. Đĩa đầy có thể ảnh hưởng V4. Lỡ hạn thì ghi nhận khoảng trống, không sửa đồng hồ. Khi SSH thoát thành công và trả đúng một dòng OK, Mac chỉ ghi các mã cảnh báo khớp nguyên dòng kết thúc bằng LF. Kiểm banner SSH trong môi trường thử, kể cả khi dài hơn 1 KiB. Nội dung chẩn đoán thô không được ghi vào nhật ký.

| Mã cảnh báo | Đối chiếu |
|---|---|
| `OFFHOST_TIME_MACHINE` | Dừng. Kiểm lại từng loại trừ ở §9, kể cả thư mục cô lập. |
| `OFFHOST_SYNC_SCOPE` | Dừng. Đối chiếu đường dẫn, inode, cấu hình đồng bộ và biên bản trước khi xác nhận lại. |
| `OFFHOST_ACK_RECOVERED` | Kiểm con trỏ với biên nhận tải hợp lệ mới nhất và giờ nhận gốc. |
| `OFFHOST_DRILL_RECOVERED` | Kiểm biên nhận diễn tập mới nhất theo giờ thực hiện, kể cả lần thất bại. So ID, SHA và giờ thực hiện với nhật ký bên gửi. Kiểm giờ nhận theo bước 4 hoặc 5 dưới đây. |
| `OFFHOST_DUMP_MISSING` | Giữ con trỏ hợp lệ mới hơn. Tìm nguyên nhân mất dump. ACK cũ không chứng minh kho hiện đủ. |
| `OFFHOST_V4_TIMESTAMP_SKIPPED` | Kiểm tên tệp và giờ máy chủ trong nhật ký bộ xuất. Bộ xuất vẫn yêu cầu một cặp V4 hợp lệ trong hạn. |
| `OFFHOST_DUMP_REVERIFIED` | Kiểm lý do đổi danh tính tệp. Chỉ bộ xuất được ghim lại sau khi băm toàn bộ, khớp metadata, tệp SHA và ACK riêng nếu có. |

Giữ các tệp `invalid-ack-*.bin` và `invalid-drill-*.bin` ở quyền 0600. Tệp có phần `-link-` chứa nguyên byte liên kết. Chỉ cho thu hẹp quyền con trỏ do chính tài khoản dịch vụ sở hữu, một liên kết và quyền 0604, 0640 hoặc 0644. Với diễn tập, con trỏ phải khớp trọn vẹn với bản riêng trước khi sửa quyền.

**Đối soát diễn tập khi thẻ báo “Lỗi biên nhận”**

Nếu có `drill-sender.pending`, cả lệnh diễn tập trực tiếp và lệnh gửi lại đều dừng với `OFFHOST_DRILL_LOG_PENDING`. Đối soát theo §11 bước 4 trước. Chỉ gửi lại ID đã có kết quả ghi nhật ký được xác nhận. Không dùng ID của lượt đã đóng sự cố bằng `reconcile` để xác nhận đạt.

Máy chủ trả `OFFHOST_DRILL_RECEIPT` khi không xác minh được chứng cứ. Máy gửi có thể báo `OFFHOST_DRILL_ACK`. Con trỏ cụt dù còn ID và bản riêng nguyên vẹn, bản riêng đang được trỏ tới có quyền 0644 hoặc bất kỳ tệp `invalid-drill-*` nào chưa đối soát đều chặn cả lần gửi lại lẫn lần mới.

**Đối chiếu với nhật ký bên gửi ngay cả khi thẻ xanh.** Nếu mất cả con trỏ lẫn bản riêng mới nhất, máy chủ có thể chỉ còn dấu vết của lần đạt cũ. Thẻ cũng có thể xanh sai nếu con trỏ bị thay bằng bản cũ hoặc nếu tệp `invalid-drill-*` bị xóa hay đổi tên trước khi đối soát.

1. Dừng gửi lại. Không xóa, đổi tên hoặc di chuyển bất kỳ tệp nào trong thư mục biên nhận ngoài quy trình này. Giữ nguyên cả `invalid-drill-*`. Ghi nhận loại tệp, chủ sở hữu, quyền và SHA-256 của từng bản đọc được an toàn. Không đi theo liên kết. Giữ bản sao nguyên byte trong kho hạn chế truy cập trước khi xử lý.
2. Xác định lần mới nhất theo giờ diễn tập trong nhật ký bên gửi, kể cả lần trượt. Đối chiếu với bản riêng bên gửi, ACK tải và chứng cứ còn lại trên máy chủ theo ID, SHA-256, giờ diễn tập, số bảng và kết quả. Ghi lại giờ nhận đầu tiên nếu còn bằng chứng. Nếu thiếu căn cứ, trùng giờ, thiếu bản riêng bên gửi hoặc có mâu thuẫn, **không gửi lại, không nghiệm thu**. Chuyển người phụ trách xác minh.
3. Sau khi xác minh và được duyệt, chỉ sửa quyền bản riêng về 0600 nếu đúng chủ, là tệp thường một liên kết và nội dung khớp. Chỉ chuyển từng chứng cứ đã đối soát sang kho lưu riêng kèm biên bản. Xử lý con trỏ theo tình trạng bản riêng mới nhất trên máy chủ ở bước 4 hoặc 5.
4. **Bản riêng mới nhất còn nguyên.** Nếu con trỏ hỏng hoặc trỏ về lần cũ, dùng bản riêng mới nhất đã đối soát để thay thế con trỏ bằng thao tác nguyên tử. Nếu chỉ mất con trỏ, gửi lại đúng ID mới nhất để dựng lại con trỏ và kiểm `OFFHOST_DRILL_RECOVERED`. Giờ nhận gốc (`drillReceivedAt`) phải giữ nguyên.
5. **Mất bản riêng mới nhất trên máy chủ.** Nếu còn con trỏ hỏng hoặc trỏ tới bản riêng đã mất, chuyển con trỏ sang kho lưu riêng theo bước 3. Chỉ gửi lại bản riêng đã xác minh có **đúng ID mới nhất trong nhật ký bên gửi**. Tuyệt đối không gửi lại ID cũ hơn vì kết quả đạt cũ có thể che mất lần trượt mới nhất. Máy chủ tạo lại bản riêng với `drillReceivedAt` là giờ nhận mới. Ghi riêng mốc này vào biên bản, giữ nguyên giờ diễn tập `verifiedAt` và mọi ghi nhận trước đó.

Khi chỉ mất ACK kéo, chờ lần tự kéo kiểm lại. Khi cần gửi lại biên nhận diễn tập, kể cả khi gặp `OFFHOST_DRILL_ACK`, chỉ chạy lệnh dưới đây sau khi đối soát. Lệnh nhận ID do người vận hành nhập và không tự kiểm tra đó có phải lần mới nhất hay không. **Chỉ nhập ID mới nhất đã xác minh.**

`RETRY_OK` chỉ xác nhận máy chủ đã nhận lại biên nhận tạm. Gửi lại ACK hoặc đối soát không tạo xác nhận cuối. Thiếu xác nhận cuối thì dừng và xin duyệt lượt mới. Kiểm lại con trỏ và bản riêng với nhật ký bên gửi. Lần trượt phải hiện “Diễn tập chưa đạt”. Chỉ nghiệm thu khi lần mới nhất thực sự đạt và thẻ khớp với chứng cứ.

```bash
{
# Mac mini
read -rp 'Mã lần diễn tập cần gửi lại? ' RUN_ID </dev/tty
python3 -IB "$HOME/.libetech-pull/release/deploy/macos/offhost_mac.py" retry "$RUN_ID"
}
```

3. **Mac mini.** `OFFHOST_DOCKER_ENDPOINT` hoặc `IMAGE_PIN` yêu cầu kiểm lại mục 10.4. `RESTORE` và `RESTORE_RECEIPT` phải dừng và kiểm nguồn. `CANCELLED` hoặc `CLEANUP_UNVERIFIED` yêu cầu kiểm bằng Docker cục bộ trước khi làm lại. Với `OFFHOST_FILEVAULT`, kiểm FileVault đã bật hoàn toàn và kho cùng thiết bị với phân vùng dữ liệu khởi động. Không bỏ qua cổng này. Timeout và tín hiệu hủy có thể bắt được đi qua bước dọn cưỡng bức và kiểm lại. Mất điện, SIGKILL hoặc daemon không phản hồi cần đối chiếu riêng. Chỉ dọn đúng container của lần thử đã xác định, không dùng prune toàn máy. Kết quả đúng là không còn tên đó.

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

4. **Giới hạn tin cậy.** Khóa kéo bị lộ cho phép tải toàn bộ dump trong cửa sổ 72 giờ và gửi ACK giả. SHA kiểm tính toàn vẹn nhưng không chứng minh nguồn khi máy chủ bị chiếm quyền. Không phục hồi dữ liệu nghi bị thay thế. Docker chỉ gắn mã và chính sách ở chế độ đọc, nhận dump qua stdin. Không gắn kho, khóa SSH hay Docker socket vào container.

5. **Thu hồi khi nghi lộ khóa, chỉ sau khi được phép.** Mac ngừng LaunchAgent. Máy chủ dừng lịch ngoài máy, vô hiệu hóa cờ và bỏ đúng dòng khóa kéo sau khi khớp vân tay. Giữ 7 bản V4, tất cả biên nhận và dump. Nếu dịch vụ xuất đang chạy, đợi hoàn thành và kiểm trạng thái trước khi thay khóa. Dừng nếu không xác định được đúng một dòng, không sửa các mục khác.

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
