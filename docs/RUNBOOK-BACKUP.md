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

## 9 · OQ-72 A · Phạm vi và chuẩn bị ngoại tuyến

**Mặc định tắt.** Chỉ dùng khi cả hai phần A1 và A2 đã được rà và có phê duyệt vận hành riêng. V4 tiếp tục giữ 7 cặp gốc. Phương án A mã hóa **nguyên dump V4**, bao gồm dữ liệu đã che trong `analytics.tech_source_notes_held`. Chỉ Mac mini do Chairman kiểm soát được nhận bản mã. Cấm đưa lên kho đám mây, vào thư mục đồng bộ, Hermes hay bản sao lưu không được duyệt. Khi đổi đích phải mở lại quyết định phạm vi trước bước chuyển. Hai PR không tự bật lịch.

1. Xác nhận tuyến SSH từ Mac, tên người dùng hệ điều hành, múi giờ Mac là Asia/Ho_Chi_Minh, FileVault, dung lượng khả dụng, chế độ ngủ và quyền độc lập của tài khoản Mac. Cần Python 3.9+, OpenSSH và Docker chạy cục bộ. Không dùng Docker context từ xa. Cần image nội bộ đã kiểm có PostgreSQL 16, bash, Python 3, flock và công cụ GNU. Cố định image theo ID SHA-256 trên máy. Chạy thử ở môi trường tách biệt. Không dùng dump chưa rõ nguồn.
2. BoM Tech kiểm nguồn phát hành và bằng chứng Sigsum của [age 1.4.0](https://github.com/FiloSottile/age/releases/tag/v1.4.0). Kiểm kiến trúc và ghim SHA-256 của từng tệp thực thi đã xác minh. Linux và macOS có thể khác nhau. Không tải rồi chạy trực tiếp. Cất age trên máy chủ ở `~/.local/libexec/libetech/age/1.4.0/age` và trên Mac ở `~/.libetech-pull/age`, quyền 0700.
3. Chairman dùng máy tách mạng và thiết bị rời đã mã hóa. Chạy `umask 077`, `age-keygen -o <đường-dẫn-trên-thiết-bị-rời>`, rồi `age-keygen -y <đường-dẫn-trên-thiết-bị-rời> > recipient.pub`. Giữ khóa giải mã và bản dự phòng ngoại tuyến ở hai nơi riêng. Không chép khóa bí mật lên máy chủ, đĩa Mac, repo hay chat. Chỉ chuyển tệp công khai một người nhận dạng native, có một LF cuối, kiểm SHA qua kênh độc lập. Gắn thiết bị rời khi diễn tập có người trực rồi tháo ngay.
4. Phân biệt khóa giải mã ngoại tuyến với khóa **xác thực SSH** chỉ dùng để kéo. Mac giữ khóa SSH chuyên dụng, không dùng agent, không dùng lại khóa quản trị. Không cấp quyền SSH chiều ngược lại.

## 10 · Cấu hình và bật có kiểm soát

Trên máy chủ, dùng thư mục chuẩn `~/.local/share/libetech-ai-os`, ba thư mục `config`, `backups`, `backups-offhost` quyền 0700, thuộc đúng chủ sở hữu. Giữ prefix V4 mặc định. Kiểm không có symlink, không nằm trong phạm vi quét bot. Tệp `config/recipient.pub` và `config/backup.env` quyền 0600. Bổ sung ba biến OFFHOST ở mẫu A1, mỗi biến một dòng không dấu nháy. Điền SHA-256 của age và recipient.pub đã ghim. Không thay thông số V4. Giữ `LIBETECH_OFFHOST_ENABLED=0` tới lúc được duyệt.

Tài khoản dịch vụ sở hữu đầu ra dùng một dòng riêng trong authorized_keys. Dùng đường dẫn tuyệt đối tới wrapper của bản đã kiểm, thay chỗ giữ chỗ bằng **khóa công khai SSH** của Mac. Không cho ghi vào wrapper hay truyền biến khởi động shell, HOME, PATH hoặc biến thay lệnh qua SSH. Kiểm độc lập cấu hình sshd, hạn chế IP nếu tuyến ổn định, vô hiệu hóa chuyển tiếp và không cấp shell qua khóa này.

```text
restrict,command="/ABSOLUTE/REVIEWED/scripts/offhost-serve.sh" ssh-ed25519 <MAC_PULL_PUBLIC_KEY>
```

Trên tài khoản chuyên dụng của Mac, tạo `~/.libetech-pull` và thư mục con `archives` quyền 0700 bên ngoài Drive. Dùng đường dẫn HOME chuẩn không khoảng trắng. Cài bản phát hành đã xác minh vào thư mục con `release` gồm đầy đủ script, SQL và migrations đúng phiên bản. Giữ tệp `known_hosts` với đúng alias `oq72-v4` đã đối chiếu dấu vân tay bằng kênh riêng. Tệp này, `pull_identity` và `config.json` thuộc chủ sở hữu, quyền 0600. Không chấp nhận khóa máy chủ lần đầu tự động. Mẫu dưới đây cố tình chưa chạy được.

```json
{
  "enabled": false,
  "host": "approved.invalid",
  "port": 22,
  "user": "reviewed_account",
  "ageSha256": "<verified-macos-executable-sha256>",
  "image": "sha256:<approved-local-image-id>"
}
```

Sau khi duyệt riêng, bật cờ máy chủ bằng 1, nạp riêng service và timer A1 đã kiểm vào systemd user, chạy daemon-reload rồi chỉ bật `libetech-ai-os-offhost.timer`. Không đụng hai lịch V4. Kiểm lần mã hóa 09:45 ICT thành công. Nếu V4 còn giữ khóa, dừng, điều tra rồi thử lại sau theo quyền vận hành. Trên Mac đổi enabled thành true, kiểm `plutil -lint` trên plist và đặt vào LaunchAgents của đúng người dùng. Nạp bằng `launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.liberico.libetech-offhost-pull.plist"` trong phiên người dùng. Giờ 10:00, 10:20, 10:40 theo múi giờ máy. Lịch theo lịch dân sự sẽ gộp các mốc lỡ khi thức dậy, RunAtLoad kiểm bù lúc đăng nhập. Máy tắt, bị khóa FileVault sau khởi động hoặc chưa đăng nhập có thể lỡ lịch. Kiểm bằng biên nhận thực tế.

## 11 · Kiểm dữ liệu và diễn tập

- Máy chủ chỉ chấp nhận `list`, `get <tên>`, `ack <tên> <sha256>` và `ack-drill <tên> <số-bảng> <true|false>`. Bản mã mang giờ UTC của dump gốc. Danh sách giới hạn 32 bản, 540 MiB mỗi bản và 2.160 MiB tổng khai báo. Mac đọc vào tạm riêng, fsync, đọc lại, kiểm số byte và SHA, tạo sidecar, đổi tên cùng đĩa, đồng bộ thư mục và kiểm lại trước khi ack. Mất phản hồi thì lần sau kiểm bản sẵn có rồi ack lại. Cấm ghi đè. Không lấy giờ ack làm giờ của dữ liệu.
- Máy chủ từ chối lấy sau 72 giờ và dọn khi job chạy. Máy không chạy thì cần kiểm dung lượng và tồn dư lúc phục hồi. Chỉ dọn bản mã theo mẫu ở outbox. Lịch V4 và 7 bản gốc giữ nguyên. Mac tự tính theo lịch Việt Nam, giữ hợp của 30 ngày, 8 Chủ nhật, ngày 1 trong 12 tháng và điểm mới nhất nếu mất nguồn lâu. `offhost-retention.sh` chỉ dùng đồng hồ và thư mục Mac. Khi thiếu ngày thì số điểm thực có thể ít hơn.
- Chairman trực tiếp chọn thư mục bản mã có ack, xác nhận image cục bộ và bản khôi phục khớp lược đồ. Cắm thiết bị rời riêng, gọi `offhost-drill.sh <tên.dump.age> /Volumes/<thiết-bị>/<tệp-khóa>`. Script chạy age -d -i dưới quyền người trực, giữ dữ liệu giải mã trong bộ nhớ rồi chuyển bằng stdin vào Docker tắt mạng, tmpfs 4 GiB và filesystem gốc chỉ đọc. Không mount kho lưu hay khóa vào container. Chạy verify-backup.sh V4, gồm guard trước và sau phục hồi. Chỉ đạt khi 81 bảng và 0 CSDL tạm. Kiểm `DRILL_OK`, biên nhận cục bộ, ack-drill và quan sát mới trên máy chủ. Tháo khóa sau khi xong. Chạy lần đầu, sau đổi khóa hoặc bộ khôi phục và hằng tháng theo nhắc của Cowork. Không lên lịch tự mở khóa.
- Trên /ops/status, thẻ sao lưu phải giữ hành vi V4 khi “Chưa bật”. Khi bật mà chưa có đủ bằng chứng hiện “Chưa đo”. Lệch SHA, diễn tập lỗi, tuổi dump trên 26 giờ hoặc tuổi diễn tập trên 35 ngày phải đỏ. Kiểm cả hai màu bằng dữ liệu kiểm soát. Hai lượt kéo tự động liên tiếp đúng hạn có ack trên hai dump khác nhau, diễn tập thật trên Mac đạt và thẻ đúng mới đủ căn cứ đóng OQ-72.

## 12 · Sự cố và thu hồi

Mất mạng, SSH sai dấu vân tay, hết chỗ hay bản trùng lệch hash thì giữ nguyên bản đã lưu, không tự vô hiệu hóa kiểm khóa. Kiểm lỗi OFFHOST_FAILED, OFFHOST_DENIED, lịch và dung lượng. Không sửa hash để qua kiểm. Nếu lỡ quá 72 giờ, ghi khoảng trống và đối soát bản V4 còn lại với người có quyền. Trên Mac nếu thấy thư mục tạm bị bỏ dở, kiểm bằng chứng trước khi dọn thủ công.

SSH xác thực bên nhận nhưng không có chữ ký độc lập ở lát này. Người nắm khóa kéo có thể xác nhận sai, máy chủ bị chiếm có thể sửa sổ nguồn. Đối chiếu với bản Mac và diễn tập độc lập. Khi nghi lộ khóa, gỡ đúng dòng authorized_keys, tắt timer ngoài máy và cờ riêng, bỏ nạp plist bằng launchctl bootout, cô lập bằng chứng và đối soát. Không tự xóa bản mã hoặc 7 bản V4. Khi thay người nhận, giữ khả năng khôi phục các kỳ cũ bằng khóa ngoại tuyến tương ứng.

Kiểm không mạng trong repo bằng `python3 -IB tests/offhost-client.py`. Đặt OQ72_TEST_IMAGE thành ID image thử PG16 cục bộ đã kiểm rồi chạy Vitest để chạy cả diễn tập Docker. Không coi một lần pull thủ công, ACK lặp, timer active hoặc kết quả kho giả là nghiệm thu thật.
