# DELIVERY-028 — gói phát hành 0.9.8 (preflight, trạng thái vận hành, nguồn số đo 0.3.7, sao lưu)

Ngày 07/12/2026 · nhánh nền `libetech-ai-os` · phạm vi: GIAO VIỆC 11 (V1–V4) và đóng gói phát hành `0.9.8`.

## Mức

| Mục | Đã có mã | Đã thử trên CSDL thử | Đã triển khai | Đã nghiệm thu |
|---|---|---|---|---|
| V1 · Kiểm trước khi cài (`deploy/preflight.py`, 5 phép kiểm a–e, hạ quyền Hermes dưới root) | có | có: pytest (255 ca + 475 subtest trong `tests/`), container Linux root ở PR #62–#63, PG16 (`preflight-pg16.test.ts` 2/2) | chưa trên `d1-ai1` | chưa |
| V2 · Trạng thái vận hành (`ops.observations` migration `033` + rollback, `/ops/status`, `/api/health` động, mặc định từ chối xanh) | có | có: PGlite, PostgreSQL 16 cục bộ (`ops-status.test.ts` 34/34, `ops-status-ui.test.tsx` 6/6) | chưa trên `d1-ai1` | chưa |
| V3 · Nguồn số đo thật (`gateway_state.json`, `bot-plugin` `0.3.7` ghi `plugin-runtime.json` & `outbox-status.json`, quét đĩa độc lập) | có | có: `test_bot_bridge.py`, PGlite, PostgreSQL 16 cục bộ (kèm máy chủ giả đầu-cuối trong `ops-status.test.ts`) | chưa trên `d1-ai1` | chưa |
| V4 · Sao lưu hằng ngày & phục hồi thử hằng tuần (`scripts/backup-db.sh`, `scripts/verify-backup.sh`, 4 unit, khoá `flock`, `OQ-72`) | có | có: PostgreSQL 16 cục bộ (`backup-scripts.test.ts` 11/11, `restore-rehearsal.test.ts` 20/20, `post-restore.test.ts` 35/35) và `util-linux` `flock` trong Docker Linux (Python 3.11 & 3.12) | chưa trên `d1-ai1` | chưa |
| Đóng gói `0.9.8` + `RUNBOOK-098-20261207.md` + `DELIVERY-028` | có | gói giải nén xác minh `verify-bundle.py` và `npm ci && npm run build` thoát `0` | chưa trên `d1-ai1` | chưa |

Phiên đóng gói không vào máy chủ `d1-ai1`, không khởi động lại dịch vụ nào, không gửi tin Telegram và không merge. Bản đang chạy trên `d1-ai1` theo số đo 03/12/2026 là web `0.9.7` (`releases/0.9.7-adff3a5ece04`), plugin `0.3.6`, `schema_migrations` `001`–`032`.

## Danh sách PR và merge commit (từ 0.9.7 `543ba01` tới 0.9.8 `21d0994`)

### Các PR chính trong 0.9.8 (PR #62–#67)

| PR | Nội dung | Merge commit | Cổng kiểm khi merge |
|---|---|---|---|
| [liberico-ai/ai-together#62](https://github.com/liberico-ai/ai-together/pull/62) | V1c · Hạ quyền Hermes dưới `root` trong `deploy/preflight.py`, bỏ qua đúng thư mục Hermes, củng cố schema worker | `affcfe1f1b5cbf49bf2d56119ebc238f5ff4a663` | Codex vòng cuối đạt; ma trận quyền Linux 140/140, PG16 117/117 tệp |
| [liberico-ai/ai-together#63](https://github.com/liberico-ai/ai-together/pull/63) | V1d · Đối chiếu chéo `scan_dirs` worker, vá `0444 PermissionError` trên Python ≤ 3.12, bắt `RecursionError` và non-ELOOP `OSError` | `643a0f2e494b957476512cf0f6cc1dd78c25d48f` | Cổng độc lập đạt, không P0/P1 |
| [liberico-ai/ai-together#64](https://github.com/liberico-ai/ai-together/pull/64) | V2 · Trạng thái vận hành (`ops.observations` migration `033` + rollback, `/ops/status`, `/api/health` động, F1–F5 vòng 3 cuối) | `93b8a025f5dc81a91711dc8b922675357e4ac98b` | Vòng 3 cuối: Claude Code `P0=0 P1=0 P2=7`, Codex đạt; PG16 đầy đủ đạt |
| [liberico-ai/ai-together#65](https://github.com/liberico-ai/ai-together/pull/65) | V3 · Nguồn số đo thật (`gateway_state.json`, `bot-plugin` `0.3.7` biên nhận runtime + `outbox-status.json`, S1–S3 vòng 2 cuối) | `4fe21b9c5bee20e4d0b91c84f42fdf58ef0f47f0` | Vòng 2 cuối: Claude Code `P0=0 P1=0 P2=5`, Codex `P0=0 P1=0 P2=1`; Cowork PG16 4/4 tệp (88/88 ca) |
| [liberico-ai/ai-together#66](https://github.com/liberico-ai/ai-together/pull/66) | V4 · Sao lưu hằng ngày (`scripts/backup-db.sh`), phục hồi thử hằng tuần (`scripts/verify-backup.sh`), 4 unit, `backup.env.example`, `RUNBOOK-BACKUP.md`, `OQ-72` (vòng 1 + vòng 2 S1–S6) | `eedcf5159649289df0366e0809080082cf04c360` | Vòng 2: Claude Code `P0=0 P1=0 P2=8`, Codex `P0=0 P1=2 P2=1`; Chairman chọn merge và giao sửa 2 P1 ở PR #67 |
| [liberico-ai/ai-together#67](https://github.com/liberico-ai/ai-together/pull/67) | V4 tiếp · T1–T4 (cảnh báo biên nhận cùng tên lệch SHA, thay khoá thư mục bằng `flock`, kiểm chặt `%` lẻ & UTF-8 trong URL, mã `VERIFY-ERR-DROP-TEMP-DB` trên đường lỗi) | `21d0994cbea15c47617355d8726b186ac103abc3` | Vòng 1 đạt: Claude Code `P0=0 P1=0 P2=4`, Codex `P0=0 P1=0 P2=1`; Cowork PG16 đạt |

*(Tiền đề V1 trên `libetech-ai-os` giữa `543ba01` và `#62`: PR #58 `e40ee54` tài liệu 0.9.7, PR #59 `ef77630` V1 preflight gốc, PR #60 `061231c` winner certainty, PR #61 `829949d` V1b fail-closed scans & YAML scalars.)*

## Cổng test trên commit mã cuối `f9057a180a996823e4c30759a3c22d3b2bc8d5f9`

Commit mã `f9057a180a996823e4c30759a3c22d3b2bc8d5f9` chỉ đổi trường `version` từ `0.9.7` → `0.9.8` trong `package.json` và `package-lock.json` (tách từ `21d0994c`). Commit sau của PR chỉ thêm hai tệp tài liệu `docs/RUNBOOK-098-20261207.md` và `docs/DELIVERY-028-ops-backup-release-098-20261207.md` (nằm ngoài cây mã và ngoài phạm vi `scripts/package-release.py`).

| Cổng | Lệnh chạy thật | Dòng tổng kết thật |
|---|---|---|
| Typecheck | `npm run typecheck` (`tsc --noEmit`) | thoát `0` |
| Build sạch | `rm -rf .next && npm run build` | thoát `0` (Next.js 16.4.5 Turbopack, có `/ops/status` và `/api/ops/status`) |
| Pytest (`tests/`) | `python3 -m pytest -q tests/` | `1 failed, 255 passed, 12 skipped, 475 subtests passed in 49.67s` *(xem ghi chú ngay dưới; toàn repo gồm `dashboard-plugin/tests/`: `1 failed, 270 passed, 12 skipped, 1 warning in 52.03s`)* |
| PGlite | `npx vitest run` | `Test Files  103 passed \| 17 skipped (120)` · `Tests  1688 passed \| 173 skipped (1861)` · `Duration  817.13s` |
| PostgreSQL 16 (bật tập dượt phục hồi) | `SLICE1_PG_CONTAINER=libetech-slice1-pg` + `SLICE1_TEST_DATABASE_URL` + `SLICE1_WEB_DATABASE_URL` → `npx vitest run` | `Test Files  120 passed (120)` · `Tests  1861 passed (1861)` · `Duration  792.16s` (0 bỏ qua; `restore-rehearsal.test.ts` 20/20, `post-restore.test.ts` 35/35, `backup-scripts.test.ts` 11/11, `ops-status.test.ts` 34/34, `ops-status-ui.test.tsx` 6/6, `preflight-pg16.test.ts` 2/2; 0 vai `v3_*` và 0 CSDL tạm sót) |

**Ghi chú minh bạch về 1 ca đỏ và 12 ca bỏ qua của `pytest`:**
- **12 ca bỏ qua (`tests/test_preflight_root_container.py`):** là bộ ca kiểm hạ quyền dưới `root` trong container Linux (`PREFLIGHT_RUN_ROOT_TESTS=1`), tự bỏ qua trên macOS không có `root` (đã kiểm ở PR #62–#63 trên Linux).
- **1 ca đỏ có sẵn trên `21d0994c` (`tests/test_reminder_templates.py:50`, `ReminderTemplateTests::test_the_plugin_version_moved_with_the_new_messages`):** khẳng định `self.assertEqual(bridge.VERSION, '0.3.6')` từ thời GV-5 F (`0.9.4`) và trả `AssertionError: '0.3.7' != '0.3.6'` vì PR #65 đã nâng `bot-plugin` lên `0.3.7` mà chưa cập nhật tệp test đó. Phiên đóng gói tuân thủ nguyên tắc **không sửa mã/test** trong PR release, giữ nguyên và báo rõ để xử lý ở một PR sửa 1 dòng riêng (không ảnh hưởng runtime hay mẫu tin nhắc; cả 5/5 ca còn lại của `test_reminder_templates.py` đều đạt).

## Bản đóng gói `0.9.8`

- **Tệp nén (không commit vào git):** `~/Documents/libetech-releases/libetech-ai-os-0.9.8-20261207.tar.gz` (`1.442.752` byte, **460 tệp**), đóng gói từ worktree sạch tại `f9057a180a996823e4c30759a3c22d3b2bc8d5f9` bằng `scripts/package-release.py` (kèm tệp `.sha256` cùng thư mục; `shasum -a 256 -c` báo `libetech-ai-os-0.9.8-20261207.tar.gz: OK`).
- **SHA-256 tệp `.tar.gz`:** `a96d4ee167cbf895e6e7eb3594aa3c9f458ec301d1d55ecf576b15fef67824b6`
- **`treeSha256`:** `f4baacbc6c0750daa889933e6a0c77caf7f9e575fb1339aad1b4e4fa0a8f4d59`
- **Kiểm chứng giải nén sạch:** giải nén vào thư mục trống tạm thời:
  - `python3 deploy/verify-bundle.py <thư mục>` báo đúng `Bundle verified: f4baacbc6c0750daa889933e6a0c77caf7f9e575fb1339aad1b4e4fa0a8f4d59`.
  - `npm ci && npm run build` trên bản giải nén thoát `0` (`added 98 packages`, `0 vulnerabilities`, build Next.js 16.4.5 thành công).
- **Lưu ý `deploy/BUNDLE-MANIFEST.json` trong git:** đúng theo quy trình của `scripts/package-release.py` (bỏ qua tệp manifest cũ trên đĩa và sinh mới `deploy/BUNDLE-MANIFEST.json` + `docs/SOURCE-MANIFEST.json` bên trong tệp `.tar.gz`), không sửa tệp `0.2.0` trong cây git (nhất quán với `0.9.0`–`0.9.7`).
- **Runbook nâng cấp:** `docs/RUNBOOK-098-20261207.md`.

## P2 còn tồn (từ bình luận / kiểm độc lập PR #65–#67 và đóng gói 0.9.8)

### Từ PR #65 (V3 · nguồn số đo)
1. **`ops-observer.ts` (Codex P2):** quét đĩa vẫn chấp nhận khớp khi `__init__.py` không đọc được hằng `VERSION` miễn `plugin.yaml` khớp biên nhận; cần siết nếu muốn bắt buộc đọc được cả `VERSION`.
2. **`bot-plugin/__init__.py` (`_flag_sibling_duplicate_if_detected`, Claude Code P2-1):** khi đã phát hiện bản trùng trong `sys.modules`, mỗi lượt gọi handler/hook ghi lại biên nhận dưới khoá (có thể chờ tối đa `SPOOL_LOCK_SECONDS = 1s`).
3. **`ops-observer.ts` (`scanPluginDirsForBridge`, Claude Code P2-2):** một manifest lỗi không liên quan của plugin bên thứ ba trong `hermes-agent/plugins` làm mục plugin chuyển «chưa đo» (fail-closed đúng, cần ghi thêm cách chẩn đoán vào runbook).
4. **Danh sách đường quét plugin mặc định (Claude Code P2-3):** chưa gồm đường dẫn plugin cấp dự án hay biến ghi đè bundled (cấu hình được qua `OPS_PLUGIN_SCAN_DIRS`).
5. **`bot-plugin/__init__.py:1640-1660` (Claude Code P2-4):** lô biên nhận bị tách do 413/422 mà biên nhận cuối bị từ chối thì `counts=None` và lượt đó bỏ ghi `outbox-status.json` (fail-closed, hiếm gặp).
6. **`ops-observer.ts` (`diskVersion`, Claude Code P2-5):** khi có từ 2 bản trở lên trên đĩa chỉ hiển thị bản lệch đầu tiên thay vì liệt kê đủ (vẫn bật cảnh báo đúng).

### Từ PR #66 (V4 · sao lưu, các P2 vòng 1 & vòng 2 chưa thuộc phạm vi T1–T4)
7. **Unit chờ PostgreSQL sẵn sàng:** `libetech-ai-os-backup.service` và `backup-verify.service` mới có `After=libetech-os-postgres.service`, chưa chờ socket/cổng PostgreSQL nhận kết nối.
8. **Chính sách xoay vòng giữ bản đã diễn tập đạt:** hiện giữ 7 bản mới nhất theo thời gian, chưa ưu tiên giữ riêng ít nhất 1 bản đã qua `verify-backup.sh`.
9. **Chính sách giữ cảnh báo phục hồi thử lỗi:** cân nhắc giữ cảnh báo tới lần phục hồi thử đạt kế tiếp (thay vì chỉ gắn với đúng bản mới nhất).
10. **Chuẩn hoá đường dẫn `app` so với `releases/<phiên bản>`:** 3 unit mới (`ops-observe`, `backup`, `backup-verify`) trỏ `/home/iptech/.local/share/libetech-ai-os/app`; trong `RUNBOOK-098` §4 đã hướng dẫn tạo symlink `app -> releases/0.9.8-f4baacbc6c07`.
11. **Biên nhận phục hồi thử có `verifiedAt` ở tương lai:** cần quy chuẩn rõ hơn ngoài ngưỡng lệch giờ mặc định.
12. **Khe ngắt giữa `CREATE DATABASE` và `DB_CREATED=1` (`verify-backup.sh`):** nếu bị `SIGTERM` đúng giữa hai lệnh này, CSDL tạm có thể sót khi log chỉ ghi `VERIFY-ERR-INTERRUPTED` (có thể dọn theo lệnh `SELECT datname ...` trong `RUNBOOK-BACKUP.md` §8).
13. **Lỗi ghi biên nhận `passed=false` bị nuốt trong `fail_verify`/`cleanup` (`verify-backup.sh`):** nếu ổ đĩa đầy hoàn toàn không ghi được cả tệp biên nhận nhỏ, script vẫn thoát ≠ `0` nhưng biên nhận cũ còn trên đĩa.

### Từ PR #67 (V4 tiếp · T1–T4)
14. **Kế thừa fd 9 của `flock` sang tiến trình con (`backup-db.sh`, `verify-backup.sh` — Codex P2 & Claude Code P2-2):** nếu chỉ tiến trình shell bị `SIGKILL` trong khi `pg_dump`/`psql` còn chạy, khoá chỉ tự nhả sau khi các tiến trình con giữ fd 9 kết thúc (bảo vệ khỏi chạy chồng; cần bổ sung diễn đạt rõ «và các tiến trình con đã thoát» vào `RUNBOOK-BACKUP.md` §8 ở lần sửa tới).
15. **Hai khe nhỏ trong phân tích URL (`backup-db.sh`, `verify-backup.sh` — Claude Code P2-1):** `postgresql://u:p@%zz/db` và `?user=%ff` đi qua bước parse (thất bại ở bước kết nối sau đó, không traceback); lần sau bổ sung kiểm `%` trên `netloc` và `errors="strict"` cho `parse_qs`.
16. **Biên nhận cùng tên nhưng trường SHA sai định dạng (Claude Code P2-3):** ví dụ SHA viết hoa sửa tay làm `backupReceiptSchema` bỏ qua biên nhận như không tồn tại (`verify-backup.sh` không thể sinh dạng này).
17. **Bổ sung mã `*-ERR-FLOCK-BIN`, `*-ERR-LOCK-FILE` vào `RUNBOOK-BACKUP.md` §8 và ca test phủ thêm** (SHA mong đợi null, tệp khoá là symlink/thư mục, thiếu `flock` — Claude Code P2-2, P2-4).

### Ghi nhận thêm từ lần đóng gói `0.9.8`
18. **`tests/test_reminder_templates.py:50`:** vẫn kiểm `bridge.VERSION == '0.3.6'` (tồn sau PR #65 nâng lên `0.3.7`); cần một PR nhỏ cập nhật thành `'0.3.7'`.
19. **Các câu hỏi mở giữ nguyên (không đổi trong `0.9.8`):** `OQ-64` (`release.env`), `OQ-69` (phục hồi bản lưu trước `033`), `OQ-70` (ràng buộc tenant/vai cho `libetech_ops_observer_svc`), `OQ-71` (`start_time`, `isolation: host`, thứ tự nâng web 0.9.8), **`OQ-72`** (chưa có bản sao lưu ngoài máy off-host — mất đĩa `d1-ai1` là mất cả bản lưu cục bộ).
