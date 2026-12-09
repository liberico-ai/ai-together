# DELIVERY-028 — gói phát hành 0.9.8 (preflight, trạng thái vận hành, nguồn số đo 0.3.7, sao lưu)

Ngày 07–09/12/2026 (cập nhật 09/12 PR #70 vòng 2: H1–H6, đóng gói lại `0.9.8-20261209b`) · nhánh nền `libetech-ai-os` · phạm vi: GIAO VIỆC 11 (V1–V4), hai gateway (`11/11` + `9/9` = `20/20`, kỳ vọng riêng `:11`/`:9`) và đóng gói phát hành `0.9.8`.

## Mức

| Mục | Đã có mã | Đã thử trên CSDL thử | Đã triển khai | Đã nghiệm thu |
|---|---|---|---|---|
| V1 · Kiểm trước khi cài (`deploy/preflight.py`, 5 phép kiểm a–e, hạ quyền Hermes dưới root) | có | có: pytest (257 ca + 475 subtest trong `tests/`, 0 lỗi), container Linux root ở PR #62–#63, PG16 (`preflight-pg16.test.ts` 2/2) | chưa trên `d1-ai1` | chưa |
| V2 · Trạng thái vận hành (`ops.observations` migration `033` + rollback, `/ops/status`, `/api/health` động, mặc định từ chối xanh, hỗ trợ nhiều gateway `OPS_GATEWAYS` kỳ vọng riêng `:11`/`:9`, so bằng đúng) | có | có: PG16 Cowork chạy vòng 1 tại `b7732858` (`42/42` đạt, 09/12 12:25); vòng 2 (`02ca7979`) đạt PGlite cục bộ (`ops-status.test.ts` 33 đạt / 2 bỏ qua PG16, `ops-status-ui.test.tsx` 7/7; vòng 2 PG16 Cowork chạy lại) | chưa trên `d1-ai1` | chưa |
| V3 · Nguồn số đo thật (`gateway_state.json` một hoặc nhiều gateway qua `OPS_GATEWAYS`, `bot-plugin` `0.3.7` ghi `plugin-runtime.json` & `outbox-status.json`, quét đĩa độc lập) | có | có: `test_bot_bridge.py` (`257 passed, 12 skipped, 475 subtests`), PGlite (kèm đủ ca hồi quy H1 `12+8`, `11+10`, `10+9`, `11+9`, H2 parser, H5 FA #1 trong `ops-status.test.ts`); PG16 vòng 1 Cowork `42/42`, vòng 2 Cowork chạy lại | chưa trên `d1-ai1` | chưa |
| V4 · Sao lưu hằng ngày & phục hồi thử hằng tuần (`scripts/backup-db.sh`, `scripts/verify-backup.sh`, 4 unit, khoá `flock`, `OQ-72`) | có | có: PostgreSQL 16 cục bộ (`backup-scripts.test.ts` 11/11, `restore-rehearsal.test.ts` 20/20, `post-restore.test.ts` 35/35) và `util-linux` `flock` trong Docker Linux (Python 3.11 & 3.12) | chưa trên `d1-ai1` | chưa |
| Đóng gói `0.9.8-20261209b` + `RUNBOOK-098-20261207.md` (v1.6: hai gateway `:11`/`:9`, H1/H3/H4/H5) + `DELIVERY-028` | có | gói giải nén xác minh `verify-bundle.py`, `NODE_ENV=production npm ci --include=dev --ignore-scripts && npm run build && npx tsc --noEmit` thoát `0`, `preflight.py --mode upgrade --skip-bundle-file-hashes --skip-db-check` trả `ok: true` (`0` lỗi), `bash -n` 46/46 khối + biên dịch Python + shim H1/H3/H4 | chưa trên `d1-ai1` | chưa |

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
| [liberico-ai/ai-together#68](https://github.com/liberico-ai/ai-together/pull/68) | Đóng gói `0.9.8` (`package.json`, `RUNBOOK-098-20261207.md` v1.2, `DELIVERY-028`, R1–R8, S1–S8) | `d49d4b5cee78f80ff8a26806023e4d6f9f3227d3` | Vòng 3 đạt; đóng gói `20261208` + PG16 120/120 tệp (1861/1861 ca) |
| [liberico-ai/ai-together#69](https://github.com/liberico-ai/ai-together/pull/69) | Siết runbook `0.9.8` (U1–U3, P2-2…P2-6, V1, C1–C5 — chỉ tài liệu) | `84e8a1269bff23afcaf36a6725d3c6c56f580f91` | Vòng 2 đạt; `bash -n` + shim U1–U3, C1–C5 đạt |

*(Tiền đề V1 trên `libetech-ai-os` giữa `543ba01` và `#62`: PR #58 `e40ee54` tài liệu 0.9.7, PR #59 `ef77630` V1 preflight gốc, PR #60 `061231c` winner certainty, PR #61 `829949d` V1b fail-closed scans & YAML scalars.)*

## Cổng test trên nhánh `feat/ops-098-two-gateways` (PR #70 vòng 2, đóng gói lại `0.9.8-20261209b`)

- Commit vòng 1 `0a4be2bb115d2261e3dd7c849ee0c6bb9ecd8fa7` + `b7732858266c2cf1fe764da564f3c432f2df0c80` (tách từ merge PR #69 `84e8a1269bff23afcaf36a6725d3c6c56f580f91`): hỗ trợ nhiều gateway qua `OPS_GATEWAYS`.
- Commit mã vòng 2 `02ca7979cc0504035a4c1101962416449e46f5d6`: sửa H1 (kỳ vọng riêng từng gateway `unit=đường_tệp:<số>` bắt buộc từ 2 gateway, so bằng đúng `===` ở cả collector và evaluator, thêm test hồi quy `12+8`, `11+10=21`, `10+9`, `11+9`), H2 (`OPS_GATEWAYS` có đặt nhưng rỗng báo lỗi không fallback, bắt buộc đường dẫn tuyệt đối), H5 (FA #1: khi trùng tên hồ sơ chỉ ghi số lượng trùng, không ghi tên vào `summary` hay DB).
- Commit tài liệu cuối của PR chỉ cập nhật `docs/RUNBOOK-098-20261207.md` (v1.6) và `docs/DELIVERY-028-ops-backup-release-098-20261207.md` (không nằm trong danh sách đóng gói của `scripts/package-release.py`).

| Cổng | Commit chạy | Lệnh chạy thật | Dòng tổng kết thật |
|---|---|---|---|
| Typecheck | `02ca7979` (vòng 2) | `npm run typecheck` (`tsc --noEmit`) | thoát `0` |
| Build sạch | `02ca7979` (vòng 2) | `rm -rf .next && npm run build` | thoát `0` (Next.js 16.4.5 Turbopack, có `/ops/status` và `/api/ops/status`) |
| Vitest G1/H1/H2/H5 (PGlite) | `02ca7979` (vòng 2) | `npx vitest run tests/ops-status.test.ts tests/ops-status-ui.test.tsx` | `Test Files  2 passed (2)` · `Tests  40 passed \| 2 skipped (42)` (`ops-status.test.ts` 33 đạt / 2 bỏ qua PG16-only vì Docker cục bộ tắt; `ops-status-ui.test.tsx` 7/7) |
| Vitest PG16 (Cowork) | `b7732858` (vòng 1) | Cowork chạy `ops-status.test.ts` + `ops-status-ui.test.tsx` trên PostgreSQL 16 (09/12 12:25) | `42/42` đạt (0 bỏ qua; vòng 2 commit `02ca7979` Cowork chạy kiểm lại) |
| Pytest (`tests/`) | `02ca7979` (vòng 2) | `python3 -m pytest -q tests/` | `257 passed, 12 skipped, 475 subtests passed in 49.26s` *(0 lỗi; 12 bỏ qua là `tests/test_preflight_root_container.py` chạy dưới container Linux `root` ở PR #62–#63)* |
| Preflight gói sau build (`--skip-bundle-file-hashes`) | `02ca7979` (gói `20261209b`) | `python3 -I deploy/preflight.py --mode upgrade --bundle <bản giải nén đã build> --skip-bundle-file-hashes --release-env … --expected-digest 583ef272… --hermes-root … --backup-dir … --expected-web-user iptech --skip-db-check` | `{"ok": true, "errors": [], "warnings": [], "tree_sha256": "583ef272c9f6c4c90dfc67db0ad03c25796b4295e2b6f026a50b0acd546857e3", "manifest_files_checked": false, "bundle_plugin_version": "0.3.7", "discovered": 1}` *(DB check chạy thật trên `d1-ai1` tại Khối 6.4 với PG16 thật)* |
| Cú pháp runbook & kiểm khối thật | HEAD vòng 2 | `bash -n` toàn bộ 46 khối bash + biên dịch mọi đoạn Python nhúng trong `docs/RUNBOOK-098-20261207.md`; chạy thử có shim cho H1 (`5.2`/`5.3` với `:11`/`:9`), H3 (`9.2d` khi PID IBS đổi vẫn đạt với cảnh báo, vẫn chặn `8/9` hay quá hạn), H4 (`0.1` đọc `Environment`/`ExecStart`/mặc định xác minh PID, không đọc `/proc` của IBS) và cổng hai gateway (`0.2`/`6.6`/`9.2d`) | `46/46` khối bash đạt, mọi đoạn Python biên dịch đạt; shim H1/H3/H4 đạt toàn bộ ca xanh và ca chặn |
| PostgreSQL 16 nền trước PR #70 | `f9057a18` (PR #68) | `SLICE1_PG_CONTAINER=libetech-slice1-pg` + `SLICE1_TEST_DATABASE_URL` + `SLICE1_WEB_DATABASE_URL` → `npx vitest run` | `Test Files  120 passed (120)` · `Tests  1861 passed (1861)` · `Duration  792.16s` |

## Bản đóng gói `0.9.8` (đóng gói lại `20261209b` — PR #70 vòng 2)

- **Tệp nén (không commit vào git):** `~/Documents/libetech-releases/libetech-ai-os-0.9.8-20261209b.tar.gz` (`1.455.805` byte, **460 tệp nguồn + 2 manifest = 462 tệp trong tar**; hậu tố `b` phân biệt bản đóng gói vòng 2 sau H1/H2/H5 với bản vòng 1 `-20261209`), đóng gói từ worktree sạch tại `02ca7979cc0504035a4c1101962416449e46f5d6` bằng `scripts/package-release.py` (kèm tệp `.sha256` cùng thư mục; `shasum -a 256 -c` báo `libetech-ai-os-0.9.8-20261209b.tar.gz: OK`).
- **SHA-256 tệp `.tar.gz`:** `cccf1ed1ac875b75a6e5481fc722ddcfa3b83a62bbf355f35a83ba9aeb0f864a`
- **`treeSha256`:** `583ef272c9f6c4c90dfc67db0ad03c25796b4295e2b6f026a50b0acd546857e3`
- **Thư mục đích trên `d1-ai1`:** `/home/iptech/.local/share/libetech-ai-os/releases/0.9.8-583ef272c9f6`
- **Kiểm chứng giải nén sạch vào thư mục trống:**
  - `tar -tzf` đếm đúng `462` mục (`460` tệp nguồn trong manifest + `deploy/BUNDLE-MANIFEST.json` + `docs/SOURCE-MANIFEST.json`); cả `460` tệp nguồn khớp từng byte với commit cuối của PR.
  - `python3 -I deploy/verify-bundle.py <thư mục>` báo đúng `Bundle verified: 583ef272c9f6c4c90dfc67db0ad03c25796b4295e2b6f026a50b0acd546857e3`.
  - `NODE_ENV=production npm ci --include=dev --ignore-scripts && npm run build && npx tsc --noEmit` trên bản giải nén thoát `0` (`added 98 packages`, `0 vulnerabilities`, build Next.js 16.4.5 thành công).
  - `python3 -I deploy/preflight.py --mode upgrade --skip-bundle-file-hashes --skip-db-check ...` trên đúng thư mục đã build (có `node_modules` và `.next`) trả `"ok": true` (`0` lỗi, `0` cảnh báo, `bundle_plugin_version: "0.3.7"`, `discovered: 1`).
- **Lưu ý `deploy/BUNDLE-MANIFEST.json` trong git:** đúng theo quy trình `scripts/package-release.py` (chỉ đóng gói 460 tệp thuộc các thư mục nguồn/cấu hình được liệt kê, bỏ qua tệp manifest cũ trên đĩa và sinh mới `deploy/BUNDLE-MANIFEST.json` + `docs/SOURCE-MANIFEST.json` bên trong tệp `.tar.gz`), không sửa tệp `0.2.0` trong cây git (nhất quán với `0.9.0`–`0.9.7`).
- **Runbook nâng cấp:** `docs/RUNBOOK-098-20261207.md` (v1.6 ngày 09/12: giữ nguyên toàn bộ 46 khối đơn nhiệm và các cổng U1–U3, V1, C1–C5 từ PR #68–#69; Khối 0.1 đo chỉ đọc `HERMES_HOME` của `hermes-ibs-gateway.service` qua `systemctl --user show -p Environment`/`ExecStart` + mặc định xác minh PID, bỏ hoàn toàn đọc `/proc` của IBS; Khối 0.2/6.4–6.6/9.2c–9.2d kiểm hai gateway `11/11` + `9/9` = `20/20` chỉ ghi số trùng khi trùng hồ sơ, 6.6 giữ kiểm PID IBS không đổi, 9.2d cảnh báo nếu PID IBS đổi nhưng vẫn bắt buộc `9/9` còn hạn và làm rõ đường `6.5`→`9.2c`; Khối 5.1–5.3 điền và kiểm `OPS_GATEWAYS` dạng `:11`/`:9` + `OPS_EXPECTED_PROFILES=20`; §8 mục 1 hiển thị `hermes-gateway 11/11 · hermes-ibs-gateway 9/9 · tổng 20/20`; cập nhật toàn bộ SHA và thư mục `0.9.8-583ef272c9f6`).

## P2 còn tồn (từ bình luận / kiểm độc lập PR #65–#67)

### Từ PR #65 (V3 · nguồn số đo)
1. **`ops-observer.ts` (Codex P2):** quét đĩa vẫn chấp nhận khớp khi `__init__.py` không đọc được hằng `VERSION` miễn `plugin.yaml` khớp biên nhận; cần siết nếu muốn bắt buộc đọc được cả `VERSION`.
2. **`bot-plugin/__init__.py` (`_flag_sibling_duplicate_if_detected`, Claude Code P2-1):** khi đã phát hiện bản trùng trong `sys.modules`, mỗi lượt gọi handler/hook ghi lại biên nhận dưới khoá (có thể chờ tối đa `SPOOL_LOCK_SECONDS = 1s`).
3. **`ops-observer.ts` (`scanPluginDirsForBridge`, Claude Code P2-2):** một manifest lỗi không liên quan của plugin bên thứ ba trong `hermes-agent/plugins` làm mục plugin chuyển «chưa đo» (fail-closed đúng, cần ghi thêm cách chẩn đoán vào runbook).
4. **Danh sách đường quét plugin mặc định (Claude Code P2-3):** chưa gồm đường dẫn plugin cấp dự án hay biến ghi đè bundled (cấu hình được qua `OPS_PLUGIN_SCAN_DIRS`; `RUNBOOK-098` §0.5 và §5.2 đã đo trực tiếp từ tiến trình gateway và đồng bộ tự động).
5. **`bot-plugin/__init__.py:1640-1660` (Claude Code P2-4):** lô biên nhận bị tách do 413/422 mà biên nhận cuối bị từ chối thì `counts=None` và lượt đó bỏ ghi `outbox-status.json` (fail-closed, hiếm gặp).
6. **`ops-observer.ts` (`diskVersion`, Claude Code P2-5):** khi có từ 2 bản trở lên trên đĩa chỉ hiển thị bản lệch đầu tiên thay vì liệt kê đủ (vẫn bật cảnh báo đúng).

### Từ PR #66 (V4 · sao lưu, các P2 vòng 1 & vòng 2 chưa thuộc phạm vi T1–T4)
7. **Unit chờ PostgreSQL sẵn sàng:** `libetech-ai-os-backup.service` và `backup-verify.service` mới có `After=libetech-os-postgres.service`, chưa chờ socket/cổng PostgreSQL nhận kết nối.
8. **Chính sách xoay vòng giữ bản đã diễn tập đạt:** hiện giữ 7 bản mới nhất theo thời gian, chưa ưu tiên giữ riêng ít nhất 1 bản đã qua `verify-backup.sh`.
9. **Chính sách giữ cảnh báo phục hồi thử lỗi:** cân nhắc giữ cảnh báo tới lần phục hồi thử đạt kế tiếp (thay vì chỉ gắn với đúng bản mới nhất).
10. **Chuẩn hoá đường dẫn `app` so với `releases/<phiên bản>`:** 3 unit mới (`ops-observe`, `backup`, `backup-verify`) trỏ `/home/iptech/.local/share/libetech-ai-os/app`; trong `RUNBOOK-098` §0.3, §4.3 và §9.3 đã kiểm `stat`/`readlink`, chuyển `mv -T` bản thư mục legacy nếu có, tạo symlink `ln -sfnT` và hoàn nguyên đúng trạng thái gốc khi quay lại.
11. **Biên nhận phục hồi thử có `verifiedAt` ở tương lai:** cần quy chuẩn rõ hơn ngoài ngưỡng lệch giờ mặc định.
12. **Khe ngắt giữa `CREATE DATABASE` và `DB_CREATED=1` (`verify-backup.sh`):** nếu bị `SIGTERM` đúng giữa hai lệnh này, CSDL tạm có thể sót khi log chỉ ghi `VERIFY-ERR-INTERRUPTED` (có thể dọn theo lệnh `SELECT datname ...` trong `RUNBOOK-BACKUP.md` §8).
13. **Lỗi ghi biên nhận `passed=false` bị nuốt trong `fail_verify`/`cleanup` (`verify-backup.sh`):** nếu ổ đĩa đầy hoàn toàn không ghi được cả tệp biên nhận nhỏ, script vẫn thoát ≠ `0` nhưng biên nhận cũ còn trên đĩa.

### Từ PR #67 (V4 tiếp · T1–T4)
14. **Kế thừa fd 9 của `flock` sang tiến trình con (`backup-db.sh`, `verify-backup.sh` — Codex P2 & Claude Code P2-2):** nếu chỉ tiến trình shell bị `SIGKILL` trong khi `pg_dump`/`psql` còn chạy, khoá chỉ tự nhả sau khi các tiến trình con giữ fd 9 kết thúc (bảo vệ khỏi chạy chồng; cần bổ sung diễn đạt rõ «và các tiến trình con đã thoát» vào `RUNBOOK-BACKUP.md` §8 ở lần sửa tới).
15. **Hai khe nhỏ trong phân tích URL (`backup-db.sh`, `verify-backup.sh` — Claude Code P2-1):** `postgresql://u:p@%zz/db` và `?user=%ff` đi qua bước parse (thất bại ở bước kết nối sau đó, không traceback); lần sau bổ sung kiểm `%` trên `netloc` và `errors="strict"` cho `parse_qs`.
16. **Biên nhận cùng tên nhưng trường SHA sai định dạng (Claude Code P2-3):** ví dụ SHA viết hoa sửa tay làm `backupReceiptSchema` bỏ qua biên nhận như không tồn tại (`verify-backup.sh` không thể sinh dạng này).
17. **Bổ sung mã `*-ERR-FLOCK-BIN`, `*-ERR-LOCK-FILE` vào `RUNBOOK-BACKUP.md` §8 và ca test phủ thêm** (SHA mong đợi null, tệp khoá là symlink/thư mục, thiếu `flock` — Claude Code P2-2, P2-4).

### Câu hỏi mở giữ nguyên (không đổi trong `0.9.8`)
18. **`OQ-64`** (`release.env`), **`OQ-69`** (phục hồi bản lưu trước `033`), **`OQ-70`** (ràng buộc tenant/vai cho `libetech_ops_observer_svc`), **`OQ-71`** (`start_time`, `isolation: host`, thứ tự nâng web 0.9.8), **`OQ-72`** (chưa có bản sao lưu ngoài máy off-host — mất đĩa `d1-ai1` là mất cả bản lưu cục bộ). *(Ghi chú: mục P2 cũ #18 về `tests/test_reminder_templates.py:50` đã được xử lý trong PR #68 vòng 2 theo R8.)*
