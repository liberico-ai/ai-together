# Runbook — V2 «Trạng thái vận hành» (`ops.observations` + timer quan sát, 0.9.8)

Version 1.0 · 03/12/2026 · phạm vi: GIAO VIỆC 11 · lát V2

**Trạng thái:** đã có mã, migration `033_ops_observations.sql` + `migrations/rollback/033_ops_observations.sql`, timer giao ở trạng thái **TẮT**; chưa triển khai lên `d1-ai1`.

> **Nguyên tắc chống lặp sự cố 27–28/11:** `/api/health` là thông tin tự khai báo cấu hình của tiến trình web (`selfReported: true`, `runtimeObserved: false`), **không phải** bằng chứng runtime. Tệp plugin trên đĩa khớp SHA cũng **không đủ**. Màn «Vận hành › Trạng thái» (`/ops/status`) chỉ hiện xanh khi bảng `ops.observations` có quan sát còn hạn (< 15 phút) với bằng chứng runtime của phiên bản plugin đang nạp khớp bản kỳ vọng.

## 0 · Trước khi bật

- Kiểm tra `schema_migrations` có đủ `001`–`032`. Không sửa `001`–`032`.
- Tạo bản sao lưu CSDL theo `docs/RUNBOOK-RESTORE-AFTER-023.md` §2 trước khi áp migration `033`.
- Không bật lịch nhắc (`031`, `libetech-ai-os-reminders.timer`) trong bước này.
- Không in mật khẩu, chuỗi kết nối, token hay mã nhóm Telegram vào log hoặc chat.

## 1 · Áp migration 033

Từ thư mục bản cài (login migration superuser, không dùng login web):

```bash
MIGRATION_DATABASE_URL=<chuỗi kết nối login migration> node --import tsx scripts/migrate.ts
```

Kiểm tra:
- `SELECT version FROM schema_migrations WHERE version = '033';` trả 1 dòng (`033`).
- `SELECT rolname, rolcanlogin, rolinherit, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN ('libetech_ops_observer', 'libetech_ops_observer_svc') ORDER BY 1;`

## 2 · Đặt mật khẩu và tạo tệp cấu hình `ops-observe.env` (mode `0600`)

Migration `033` **không** đặt mật khẩu cho `libetech_ops_observer_svc`. Người vận hành đặt mật khẩu ngẫu nhiên ngoài repo:

```sql
ALTER ROLE libetech_ops_observer_svc WITH PASSWORD '<mật khẩu ngẫu nhiên tạo tại chỗ>';
```

Tạo tệp `/home/iptech/.local/share/libetech-ai-os/config/ops-observe.env` với quyền `0600` (chỉ chủ sở hữu `iptech` đọc được):

```bash
OPS_OBSERVER_DATABASE_URL=postgresql://libetech_ops_observer_svc:<password>@127.0.0.1:5547/libetech_ai_os
LIBETECH_TENANT_ID=<UUID tenant>
OPS_GATEWAY_UNIT=hermes-gateway.service
OPS_OUTBOX_UNIT=libetech-ai-os-outbox
OPS_REMINDERS_UNIT=libetech-ai-os-reminders
OPS_EXPECTED_PLUGIN_VERSION=<phiên bản plugin lấy từ manifest bản phát hành — bắt buộc khai, không có mặc định>
OPS_EXPECTED_PROFILES=<số hồ sơ gateway kỳ vọng, ví dụ 20 — bắt buộc khai trong ops-observe.env, không có mặc định>
OPS_REMINDERS_EXPECTED=disabled
OPS_REQUIRED_PLUGIN_PROFILES=libetech
OPS_GATEWAY_STATUS_FILE=/home/iptech/.local/share/libetech-ai-os/runtime/gateway-status.json
OPS_PLUGIN_RUNTIME_FILE=/home/iptech/.local/share/libetech-ai-os/runtime/plugin-runtime.json
OPS_OUTBOX_STATUS_FILE=/home/iptech/.local/share/libetech-ai-os/runtime/outbox-status.json
OPS_PLUGIN_DISK_MANIFEST=/home/iptech/.hermes/profiles/libetech/plugins/libetech-ai-os-bridge/plugin.yaml
OPS_BACKUP_DIR=/home/iptech/.local/share/libetech-ai-os/backups
OPS_BACKUP_VERIFY_RECEIPT=/home/iptech/.local/share/libetech-ai-os/backups/latest-restore-receipt.json
# Tuỳ chọn: trần dung lượng (byte) bộ thu thập tự băm SHA-256 bản sao lưu (mặc định 536870912 = 512 MiB)
# OPS_BACKUP_MAX_HASH_BYTES=536870912
```

> Lưu ý:
> - **Mặc định từ chối xanh:** mọi đánh giá chỉ lấy trên **lần đo mới nhất** (`run_id` có `created_at` mới nhất theo giờ CSDL); các tệp JSON runtime (`OPS_GATEWAY_STATUS_FILE`, `OPS_PLUGIN_RUNTIME_FILE`, `OPS_OUTBOX_STATUS_FILE`, `OPS_BACKUP_VERIFY_RECEIPT`) không được là symlink hay world-writable (`chmod 0600`), và **bắt buộc** mang `observedAt` còn hạn (< 15 phút) do nguồn sinh (không dùng giờ sửa tệp `mtime`).
> - **Một nguồn kỳ vọng duy nhất (`ops-observe.env`):** `OPS_EXPECTED_PROFILES`, `OPS_EXPECTED_PLUGIN_VERSION` và `OPS_REMINDERS_EXPECTED` chỉ khai tại cấu hình của bộ thu thập (`ops-observe.env`) và được bộ thu thập ghi vào từng dòng quan sát (không bao giờ lấy từ tệp bằng chứng, không có mặc định viết cứng — thiếu bất kỳ kỳ vọng nào sẽ báo «chưa đo»). Tiến trình web **không** đọc `OPS_EXPECTED_PROFILES` hay phiên bản plugin kỳ vọng từ môi trường web (tránh lệch hai nguồn cấu hình).
> - **Lịch nhắc (`OPS_REMINDERS_EXPECTED=disabled|enabled`):**
>   - `disabled` (cấu hình mặc định hiện tại trên `d1-ai1`, không bật lịch nhắc `031`): unit chưa cài (`LoadState=not-found`) hoặc timer đang tắt → «Đang tắt (đúng cấu hình)» (khớp kỳ vọng); nếu timer đang bật → cảnh báo.
>   - `enabled`: chỉ xanh khi unit đã cài, timer đang bật, lần chạy gần nhất còn hạn (< 30 phút) và thoát `0`.
>   - Không khai hoặc giá trị khác → «chưa đo».
> - **Sao lưu:** bộ thu thập bắt buộc tự băm SHA-256 theo luồng nội dung hiện tại của bản sao lưu (trần mặc định 512 MiB, nâng qua `OPS_BACKUP_MAX_HASH_BYTES`) để đối chiếu với tệp `.sha256` đi kèm và từ chối tệp `0` byte hoặc lệch SHA. Tệp vượt trần băm mà bộ thu thập không tự băm được nội dung hiện tại luôn báo **«chưa đo»**, kể cả khi có `.sha256` và biên nhận phục hồi cũ khớp nhau.
> - Xem `docs/OPEN-QUESTIONS.md` OQ-67 và OQ-68 để xác nhận nguồn xuất JSON từ Hermes trên `d1-ai1`.

## 3 · Thử `--dry-run` trước khi bật timer

```bash
set -a && source /home/iptech/.local/share/libetech-ai-os/config/ops-observe.env && set +a
/home/iptech/.local/share/libetech-ai-os/node/bin/node --import tsx scripts/observe-ops.ts --dry-run
```

Xác nhận stdout chỉ in JSON tóm tắt (`event: "ops_observe_dry_run"`, `count`, `statuses`), không in chuỗi kết nối hay mã nhóm.

## 4 · Cài và bật unit `systemd --user` (chỉ khi có phê duyệt)

```bash
install -m 0600 deploy/libetech-ai-os-ops-observe.service ~/.config/systemd/user/
install -m 0600 deploy/libetech-ai-os-ops-observe.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now libetech-ai-os-ops-observe.timer
```

## 5 · Nghiệm thu vận hành trên máy chủ

1. Mở `/ops/status` bằng tài khoản quản trị hoặc BoM Tech: xác nhận thấy trạng thái của 5 hạng mục (gateway, plugin đang nạp theo hồ sơ, outbox, nhắc đang tắt đúng cấu hình, sao lưu gần nhất).
2. Mở `/api/health`: xác nhận `selfReported: true`, `runtimeObserved: false`, `integrations.botWriteFlow` phản ánh đúng cấu hình thật (không còn viết cứng `not-connected`).
3. Thử tắt timer quá 15 phút: màn hình `/ops/status` phải chuyển sang **«chưa đo»**, không hiện xanh.
4. Nếu một hồ sơ nạp bản plugin cũ (ví dụ `0.3.2` trong khi kỳ vọng `0.3.6`): màn hình phải hiện **cảnh báo lệch bản**, không hiện xanh.

## 6 · Quay lại và phục hồi bản sao lưu trước 033

- **Tắt timer:** `systemctl --user disable --now libetech-ai-os-ops-observe.timer`.
- **Giữ migration `033` và lịch sử `ops.observations` trên CSDL thật.** Tệp `migrations/rollback/033_ops_observations.sql` chỉ dùng cho bản thử trắng (đặt `SET LOCAL row_security = off`, khoá bảng `ACCESS EXCLUSIVE`, từ chối khi đã có dòng trong `ops.observations`, khi có migration sau `033`, hoặc khi chạy bằng vai chủ bảng không có `BYPASSRLS`).
- **Phục hồi từ bản sao lưu cũ (`001`–`032`) sau khi gói đã có `033`:** theo hợp đồng có sẵn trong `docs/RUNBOOK-RESTORE-AFTER-023.md` §3.1 và `deploy/restore-plan.py` (tương tự bản lưu trước `024`/`031`), `restore-plan.py` từ chối nạp thẳng bản lưu `001`–`032` vào đích đã áp `033` vì thiếu bảng `ops.observations`. Đường phục hồi đúng: tạo CSDL đích chỉ với migration `001`–`032`, chạy các bước kiểm và nạp (`restore-plan.py`, `pre-restore.sql`, `pg_restore`, `post-restore.sql`), sau đó mới áp `migrations/033_ops_observations.sql` lên tiếp. Xem thêm `docs/OPEN-QUESTIONS.md` OQ-69.
