# Runbook — V2 + V3 «Trạng thái vận hành & Nguồn số đo» (`ops.observations` + `bot-plugin` 0.3.7, 0.9.8)

Version 1.1 · 05/12/2026 · phạm vi: GIAO VIỆC 11 · lát V2 + lát V3 («nguồn số đo»)

**Trạng thái:** đã có mã V2 + V3, migration `033_ops_observations.sql` + `migrations/rollback/033_ops_observations.sql`, `bot-plugin` `0.3.7`, timer quan sát giao ở trạng thái **TẮT**; chưa triển khai lên `d1-ai1`.

> **Nguyên tắc chống lặp sự cố 27–28/11:** `/api/health` là thông tin tự khai báo cấu hình của tiến trình web (`selfReported: true`, `runtimeObserved: false`), **không phải** bằng chứng runtime. Tệp plugin trên đĩa khớp SHA cũng **không đủ**. Màn «Vận hành › Trạng thái» (`/ops/status`) chỉ hiện xanh khi bảng `ops.observations` có quan sát còn hạn (< 15 phút theo giờ CSDL) với bằng chứng runtime trực tiếp của gateway Hermes (`gateway_state.json`), biên nhận gắn PID của `bot-plugin` đang nạp (`plugin-runtime.json`), số đếm outbox (`outbox-status.json`), trạng thái lịch nhắc khớp kỳ vọng, và bản sao lưu tự băm SHA-256.

## 0 · Trước khi bật

- Kiểm tra `schema_migrations` có đủ `001`–`032`. Không sửa `001`–`032`.
- Tạo bản sao lưu CSDL theo `docs/RUNBOOK-RESTORE-AFTER-023.md` §2 trước khi áp migration `033`.
- Không bật lịch nhắc (`031`, `libetech-ai-os-reminders.timer`) trong bước này.
- Không dựng job sao lưu trong lát V3: nếu `OPS_BACKUP_DIR` chưa có bản sao lưu + `.sha256` khớp, mục sao lưu sẽ giữ trạng thái **«chưa đo»** (không giả xanh) cho tới lát backup riêng.
- Không in mật khẩu, chuỗi kết nối, token hay mã nhóm Telegram vào log hoặc chat.

## 1 · Áp migration 033 và nâng gói web 0.9.8

Từ thư mục bản cài (login migration superuser, không dùng login web):

```bash
MIGRATION_DATABASE_URL=<chuỗi kết nối login migration> node --import tsx scripts/migrate.ts
```

Kiểm tra:
- `SELECT version FROM schema_migrations WHERE version = '033';` trả 1 dòng (`033`).
- `SELECT rolname, rolcanlogin, rolinherit, rolsuper, rolbypassrls FROM pg_roles WHERE rolname IN ('libetech_ops_observer', 'libetech_ops_observer_svc') ORDER BY 1;`
- Web 0.9.8 cần chạy trước khi kỳ vọng `outbox-status.json`, vì `POST /api/bridge/outbox/pull` và `POST /api/bridge/outbox/receipts` từ bản này trả kèm `counts: { pending, uncertain, dead }` sau khi áp trạng thái trong cùng giao dịch RLS để worker `--once` ghi đúng số từ backend (không tự suy luận, không bịa số 0).

## 2 · Đặt mật khẩu và tạo tệp cấu hình `ops-observe.env` (mode `0600`)

Migration `033` **không** đặt mật khẩu cho `libetech_ops_observer_svc`. Người vận hành đặt mật khẩu ngẫu nhiên ngoài repo:

```sql
ALTER ROLE libetech_ops_observer_svc WITH PASSWORD '<mật khẩu ngẫu nhiên tạo tại chỗ>';
```

Sao chép mẫu `deploy/ops-observe.env.example` thành `/home/iptech/.local/share/libetech-ai-os/config/ops-observe.env` với quyền `0600` (chỉ chủ sở hữu `iptech` đọc được), điền mật khẩu và `LIBETECH_TENANT_ID` theo đúng đường dẫn thực đo trên `d1-ai1` (03/12/2026):

```bash
OPS_OBSERVER_DATABASE_URL=postgresql://libetech_ops_observer_svc:<password>@127.0.0.1:5547/libetech_ai_os
LIBETECH_TENANT_ID=<UUID tenant>
OPS_GATEWAY_UNIT=hermes-gateway.service
OPS_OUTBOX_UNIT=libetech-ai-os-outbox
OPS_REMINDERS_UNIT=libetech-ai-os-reminders
OPS_EXPECTED_PLUGIN_VERSION=0.3.7
OPS_EXPECTED_PROFILES=20
OPS_REMINDERS_EXPECTED=disabled
OPS_REQUIRED_PLUGIN_PROFILES=libetech
# N1: đọc trực tiếp tệp trạng thái thật của Hermes (ưu tiên hơn OPS_GATEWAY_STATUS_FILE; chỉ đọc, chấp nhận 0664, chặn symlink/0666)
OPS_HERMES_GATEWAY_STATE_FILE=/home/iptech/.hermes/gateway_state.json
# Tương thích ngược (chỉ dùng nếu chưa đặt OPS_HERMES_GATEWAY_STATE_FILE):
# OPS_GATEWAY_STATUS_FILE=/home/iptech/.local/share/libetech-ai-os/runtime/gateway-status.json
# N2 + S1: biên nhận runtime do bot-plugin 0.3.7 ghi atomic 0600 khi register(ctx) chạy trong gateway
OPS_PLUGIN_RUNTIME_FILE=/home/iptech/.hermes/profiles/libetech/runtime/libetech-ai-os/plugin-runtime.json
# S1: thư mục quét plugin độc lập trên đĩa (mặc định đúng 2 thư mục thực đo 03/12 trên d1-ai1)
OPS_PLUGIN_SCAN_DIRS=/home/iptech/.hermes/hermes-agent/plugins:/home/iptech/.hermes/profiles/libetech/plugins
# N3 + S2: số đếm outbox do bot-plugin --once ghi atomic 0600 từ phản hồi backend sau khi áp biên nhận
OPS_OUTBOX_STATUS_FILE=/home/iptech/.hermes/profiles/libetech/runtime/libetech-ai-os/outbox-status.json
OPS_PLUGIN_DISK_MANIFEST=/home/iptech/.hermes/profiles/libetech/plugins/libetech-ai-os-bridge/plugin.yaml
OPS_BACKUP_DIR=/home/iptech/.local/share/libetech-ai-os/backups
OPS_BACKUP_VERIFY_RECEIPT=/home/iptech/.local/share/libetech-ai-os/backups/latest-restore-receipt.json
# Tuỳ chọn: trần dung lượng (byte) bộ thu thập tự băm SHA-256 bản sao lưu (mặc định 536870912 = 512 MiB)
# OPS_BACKUP_MAX_HASH_BYTES=536870912
```

> Lưu ý vận hành (V2 + V3):
> - **Mặc định từ chối xanh:** mọi đánh giá chỉ lấy trên **lần đo mới nhất** (`run_id` có `created_at` mới nhất theo giờ CSDL); các tệp JSON không được là symlink hay world-writable (`0666`), và không bao giờ dùng giờ sửa tệp (`mtime`) làm `observedAt`.
> - **Một nguồn kỳ vọng duy nhất (`ops-observe.env`):** `OPS_EXPECTED_PROFILES`, `OPS_EXPECTED_PLUGIN_VERSION` và `OPS_REMINDERS_EXPECTED` chỉ khai tại cấu hình của bộ thu thập (`ops-observe.env`) và được bộ thu thập ghi vào từng dòng quan sát (không lấy từ tệp bằng chứng, không có mặc định viết cứng — thiếu bất kỳ kỳ vọng nào sẽ báo «chưa đo»). Tiến trình web **không** đọc các biến kỳ vọng này từ môi trường web.
> - **Gateway Hermes (`OPS_HERMES_GATEWAY_STATE_FILE`, N1):** đọc **chỉ đọc** `/home/iptech/.hermes/gateway_state.json` (chấp nhận quyền `0664` của Hermes, từ chối symlink và `0666`), không khóa và không sửa tệp của Hermes. Chỉ tính xanh khi `gateway_state === "running"`, `pid === MainPID` của `hermes-gateway.service`, `updated_at` còn hạn (< 15 phút), mọi trường khớp lược đồ `bf0203a7`, và số adapter Telegram ở trạng thái `connected` trong `served_profiles` (gồm `<profile>:telegram` và khóa trần `telegram` của hồ sơ `default`) đạt `OPS_EXPECTED_PROFILES` (`20/20`).
> - **Plugin runtime (`OPS_PLUGIN_RUNTIME_FILE` + `OPS_PLUGIN_SCAN_DIRS`, N2 + S1):** `bot-plugin` `0.3.7` tự ghi atomic `0600` trong `register(ctx)` với `verificationMethod: "runtime_receipt"`, `loadedVersion`, `loadedPath`, `observedAt`, `gatewayPid`, và `gatewayStartTime` (`/proc/self/stat` trường 22 trên Linux), đồng thời dò `sys.modules` trong `register(ctx)` và mỗi lần handler/hook được gọi để bật `duplicateDetected: true` nếu thấy module bridge thứ hai. Biên nhận gắn PID **không** hết hạn chỉ vì gateway sống lâu hơn 15 phút; nó hợp lệ chừng nào `gatewayPid == MainPID`, vượt qua kiểm tra `start_time`, **VÀ** bộ thu thập xác minh độc lập trên đĩa qua `OPS_PLUGIN_SCAN_DIRS` (mặc định `/home/iptech/.hermes/hermes-agent/plugins` và `/home/iptech/.hermes/profiles/libetech/plugins`) rằng chỉ có **duy nhất 1 bản** `libetech-ai-os-bridge` có version (và `VERSION` trong `__init__.py`) khớp `loadedVersion` và khớp đường dẫn `loadedPath`. Có từ 2 bản trở lên trên đĩa (kể cả bản cũ không tự ghi biên nhận như `0.3.2`) hoặc version/đường dẫn lệch → cảnh báo (không xanh); không quét được hoặc không tìm thấy bản nào → **«chưa đo»**. Lượt chạy `--once` của outbox **không bao giờ** ghi `plugin-runtime.json`.
> - **Outbox (`OPS_OUTBOX_STATUS_FILE`, N3 + S2):** cuối mỗi pass `--once` thành công với `send-journal.jsonl` nguyên vẹn và không còn biên nhận chờ gửi lại, worker ghi atomic `0600` tệp `outbox-status.json` (`observedAt`, `pendingCount`, `uncertainCount`, `deadCount`) bằng **đúng số `counts` do backend trả về sau khi áp biên nhận** (từ `POST /api/bridge/outbox/receipts` khi có biên nhận được gửi trong lượt, hoặc từ `POST /api/bridge/outbox/pull` ở lượt rảnh không có delivery — worker không tự suy luận chuyển trạng thái). **Phạm vi số đếm:** phản ánh tập dòng `outbox_messages` thuộc **các dự án của các kênh intake đã cấu hình cộng DM/pool mà RLS của vai `libetech_intake` nhìn thấy, không phải toàn bộ tenant**. Nếu pass lỗi, journal hỏng, có delivery bị bỏ qua, hoặc backend không trả `counts`, worker **không** ghi tệp (để tệp cũ tự hết hạn 15 phút sang «chưa đo»), không bao giờ bịa số `0`.
> - **Lịch nhắc (`OPS_REMINDERS_EXPECTED=disabled|enabled`, N0):**
>   - `disabled` (cấu hình hiện tại trên `d1-ai1`, không bật lịch nhắc `031`): chỉ coi là «Đang tắt (đúng cấu hình)» khi `LoadState=not-found` **hoặc** timer có đồng thời `ActiveState=inactive` và `UnitFileState` thuộc `{disabled, masked, static, indirect}`. Trạng thái chuyển tiếp (`activating`, `deactivating`, `reloading`), không rõ, hoặc unit `loaded + inactive` nhưng trống `UnitFileState` đều trả **«chưa đo»** (không xanh). Nếu timer đang bật → cảnh báo.
>   - `enabled`: chỉ xanh khi unit đã cài, timer đang bật, lần chạy gần nhất còn hạn (< 30 phút) và thoát `0`.
> - **Sao lưu:** bộ thu thập bắt buộc tự băm SHA-256 theo luồng nội dung hiện tại của bản sao lưu (trần mặc định 512 MiB, nâng qua `OPS_BACKUP_MAX_HASH_BYTES`) để đối chiếu với tệp `.sha256` đi kèm và từ chối tệp `0` byte hoặc lệch SHA. Tệp vượt trần băm hoặc chưa có bản lưu luôn báo **«chưa đo»**.
> - Xem [OQ-67](OPEN-QUESTIONS.md#oq-67), [OQ-68](OPEN-QUESTIONS.md#oq-68) và [OQ-71](OPEN-QUESTIONS.md#oq-71) để đối chiếu nguồn số đo và giới hạn xác minh. Với Hermes `bf0203a7`, kiểm `start_time` kiểu tick, chế độ `plugins.isolation: host` và yêu cầu web 0.9.8 trả `counts`.

## 3 · Thứ tự bật nguồn số đo V3 (chỉ khi có phê duyệt triển khai)

1. **Chạy `deploy/preflight.py`** kiểm gói 0.9.8, unit `systemd --user` và chắc chắn không có bản sao lạc của `libetech-ai-os-bridge` trong `/home/iptech/.hermes/hermes-agent/plugins` và `/home/iptech/.hermes/profiles/libetech/plugins`.
2. **Triển khai web 0.9.8 và áp migration `033`** (xem §1) để `/api/bridge/outbox/pull` trả `counts` và `/ops/status` sẵn sàng.
3. **Cài `bot-plugin` `0.3.7`** vào `/home/iptech/.hermes/profiles/libetech/plugins/libetech-ai-os-bridge` (kiểm `plugin.yaml` ghi `version: "0.3.7"` và `__init__.py` ghi `VERSION = "0.3.7"`).
4. **Khởi động lại `hermes-gateway.service` MỘT LẦN** để tiến trình gateway nạp `0.3.7` và gọi `register(ctx)`:
   ```bash
   systemctl --user restart hermes-gateway.service
   ```
5. **Xác minh hai tệp biên nhận runtime mới** (chỉ đọc metadata, không in bí mật):
   - Kiểm `stat -c '%a %n' /home/iptech/.hermes/profiles/libetech/runtime/libetech-ai-os/plugin-runtime.json` trả quyền `600`, `loadedVersion: "0.3.7"`, `verificationMethod: "runtime_receipt"`, `duplicateDetected: false`, `gatewayPid` khớp `MainPID` của `hermes-gateway.service`.
   - Sau lượt chạy tiếp theo của `libetech-ai-os-outbox.timer` (mỗi 1 phút), kiểm `stat -c '%a %n' /home/iptech/.hermes/profiles/libetech/runtime/libetech-ai-os/outbox-status.json` trả quyền `600` với `observedAt` mới và `pendingCount`/`uncertainCount`/`deadCount`.
6. **Chạy `--dry-run` của bộ thu thập trước khi bật timer:**
   ```bash
   set -a && source /home/iptech/.local/share/libetech-ai-os/config/ops-observe.env && set +a
   /home/iptech/.local/share/libetech-ai-os/node/bin/node --import tsx scripts/observe-ops.ts --dry-run
   ```
   Xác nhận stdout chỉ in JSON tóm tắt (`event: "ops_observe_dry_run"`, `count`, `statuses`), không in chuỗi kết nối hay mã nhóm; kiểm `gateway:hermes-gateway`, `plugin_runtime:profile:libetech`, `outbox:libetech-ai-os-outbox` đạt `ok` và `reminders:libetech-ai-os-reminders` đạt `disabled` (mục `backup` giữ `unmeasured` cho tới khi có bản sao lưu thật).

## 4 · Cài và bật unit `systemd --user` (chỉ khi có phê duyệt)

```bash
install -m 0600 deploy/libetech-ai-os-ops-observe.service ~/.config/systemd/user/
install -m 0600 deploy/libetech-ai-os-ops-observe.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now libetech-ai-os-ops-observe.timer
```

## 5 · Nghiệm thu vận hành trên máy chủ

1. Mở `/ops/status` bằng tài khoản quản trị hoặc BoM Tech: xác nhận thấy trạng thái thực đo của 5 hạng mục (gateway `20/20` từ `gateway_state.json`, plugin `0.3.7` đang nạp theo PID gateway, outbox `dead=0, uncertain=0`, nhắc đang tắt đúng cấu hình, sao lưu gần nhất).
2. Mở `/api/health`: xác nhận `selfReported: true`, `runtimeObserved: false`, `integrations.botWriteFlow` phản ánh đúng cấu hình thật (không còn viết cứng `not-connected`).
3. Thử tắt timer quan sát quá 15 phút: màn hình `/ops/status` phải chuyển sang **«chưa đo»**, không hiện xanh.
4. Kiểm thử định kỳ PID: nếu `gateway_state.json` chuyển PID mới mà `plugin-runtime.json` vẫn giữ PID cũ (hoặc có bản sao trùng tên trong cùng PID), mục plugin phải lập tức rời trạng thái xanh («chưa đo» hoặc cảnh báo).

## 6 · Quay lại và phục hồi bản sao lưu trước 033

- **Tắt timer:** `systemctl --user disable --now libetech-ai-os-ops-observe.timer`.
- **Giữ migration `033` và lịch sử `ops.observations` trên CSDL thật.** Tệp `migrations/rollback/033_ops_observations.sql` chỉ dùng cho bản thử trắng (đặt `SET LOCAL row_security = off`, khoá bảng `ACCESS EXCLUSIVE`, từ chối khi đã có dòng trong `ops.observations`, khi có migration sau `033`, hoặc khi chạy bằng vai chủ bảng không có `BYPASSRLS`).
- **Phục hồi từ bản sao lưu cũ (`001`–`032`) sau khi gói đã có `033`:** theo hợp đồng có sẵn trong `docs/RUNBOOK-RESTORE-AFTER-023.md` §3.1 và `deploy/restore-plan.py` (tương tự bản lưu trước `024`/`031`), `restore-plan.py` từ chối nạp thẳng bản lưu `001`–`032` vào đích đã áp `033` vì thiếu bảng `ops.observations`. Đường phục hồi đúng: tạo CSDL đích chỉ với migration `001`–`032`, chạy các bước kiểm và nạp (`restore-plan.py`, `pre-restore.sql`, `pg_restore`, `post-restore.sql`), sau đó mới áp `migrations/033_ops_observations.sql` lên tiếp. Xem thêm [OQ-69](OPEN-QUESTIONS.md#oq-69).
