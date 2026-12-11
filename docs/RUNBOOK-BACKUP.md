# Runbook — V4 «Sao lưu & Phục hồi thử định kỳ» (0.9.8)

Version 1.1 · 11/12/2026 · phạm vi: GIAO VIỆC 11 · lát V4 («sao lưu»; bổ sung mã lỗi `*-ERR-FLOCK-BIN` và `*-ERR-LOCK-FILE` ở §8)

**Trạng thái:** đã có mã job sao lưu (`scripts/backup-db.sh`), job phục hồi thử (`scripts/verify-backup.sh`), bộ 4 unit `systemd --user` giao ở trạng thái **TẮT** (`deploy/libetech-ai-os-backup.{service,timer}` và `deploy/libetech-ai-os-backup-verify.{service,timer}`), và mẫu cấu hình `deploy/backup.env.example`; chưa triển khai lên `d1-ai1`.

> **Giới hạn quan trọng (xem `docs/OPEN-QUESTIONS.md` OQ-72):** Lát V4 chỉ lưu bản sao tại đĩa cục bộ trên `d1-ai1` (`/home/iptech/.local/share/libetech-ai-os/backups`). **Chưa có bản sao ngoài máy (off-host).** Nếu hỏng ổ đĩa hoặc mất máy chủ `d1-ai1`, cả CSDL đang chạy lẫn các bản sao lưu cục bộ trên cùng đĩa sẽ mất cùng lúc. Mọi quyết định về điểm lưu ngoài máy và mã hoá bản sao thuộc OQ-72 (lát riêng sau V4).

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
| `BACKUP-ERR-LOCK-FILE` / `VERIFY-ERR-LOCK-FILE` | Đường dẫn tệp khoá `$LIBETECH_BACKUP_DIR/.backup.lock` hoặc `.verify.lock` là symlink, thư mục hoặc không phải tệp thường (xem `scripts/backup-db.sh:170`, `scripts/verify-backup.sh:286`; đồng thời kiểm quyền/chủ sở hữu nếu không thể đặt `0600`) | Xác nhận không có lượt sao lưu/diễn tập nào đang chạy (`systemctl --user is-active`), kiểm tra `ls -ld` / `stat` trên `.backup.lock` và `.verify.lock`, điều tra và gỡ bỏ symlink/thư mục bất thường trước khi chạy lại (script tự tạo lại tệp khoá thường quyền `0600`) |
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
