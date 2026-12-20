# Runbook — kiểm trước khi cài và nâng bản (`deploy/preflight.py`)

Version 1.0 · 28/11/2026 · gói 0.9.8 (lát V1) · tham chiếu: `deploy/preflight.py`, `deploy/install-d1.sh`, `docs/RUNBOOK-095-20261127.md`, `docs/RUNBOOK-RESTORE-AFTER-023.md`

**Trạng thái:** đã có mã và bộ ca kiểm; **chưa chạy trên d1-ai1**. Phiên làm mã không vào máy chủ, không chạm d1-ai1, không gửi tin Telegram. Người vận hành (Codex) chạy lệnh này trên d1-ai1 khi có lời Chairman cho từng đợt cài hoặc nâng bản.

Runbook này quy định bước kiểm bắt buộc **trước mọi lần cài mới hoặc nâng bản** trên d1-ai1, và quy tắc kiểm bắt buộc **sau mỗi lần nâng plugin**.

## 0 · Vì sao phải có bước này

- **Sự cố thực tế 27–28/11/2026:** một bản sao lưu plugin `0.3.2` nằm trong thư mục Hermes quét plugin, cùng `name: libetech-ai-os-bridge`, đã đè lên bản `0.3.6` đang cài. Kết quả: bot chạy mã cũ dù tệp trên đĩa của bản `0.3.6` khớp SHA-256 và `/api/health` vẫn báo `ready`.
- **Rủi ro unit và gói:** cài nhầm unit `--user` (như `libetech-ai-os-outbox.service` không có `User=`) vào `/etc/systemd/system/` sẽ khiến unit chạy bằng `root` trên tệp thuộc `iptech` (`DELIVERY-020`, finding P0); `release.env` lệch gói hoặc `schema_migrations` có khe hở/đi trước gói sẽ làm đợt nâng sai bản.
- Không in token, mật khẩu, khoá, `.env` chứa bí mật hay mã nhóm Telegram vào log, PR hay kênh chung.

## 1 · Năm phép kiểm của `deploy/preflight.py`

Kịch bản chỉ dùng thư viện chuẩn Python (**tối thiểu Python 3.11**; đã kiểm tương thích Python 3.11–3.14, gồm Python 3.12 (Ubuntu 24.04 — bản trên `d1-ai1` chưa đo, OQ-65)) và chạy bằng `python3 -I` (chế độ cô lập, không nạp mô-đun từ thư mục làm việc). Kết quả là một khối JSON trên stdout; mã thoát `0` chỉ khi `"ok": true`, khác `0` ⇒ **dừng, không cài và không nâng tiếp**.

| Mục | Kiểm gì | Khi nào đỏ (dừng) |
|---|---|---|
| **(a) Plugin trùng khoá Hermes và luật chặt riêng cho cầu nối** | Quét theo thứ tự hạng nguồn của Hermes (thấp → cao): `bundled` (`~/.hermes/hermes-agent/plugins`) < `user` (`$HERMES_HOME/plugins`, với hồ sơ `libetech` là `/home/iptech/.hermes/profiles/libetech/plugins`) < `project` (nếu truyền `--project-plugin-dir`). Khi truyền `--plugin-scan-dir`, đường dẫn khớp `bundled`/`user` (kể cả qua symlink) vẫn giữ danh tính nguồn, được xếp theo đúng hạng `bundled < user < project` bất kể thứ tự tham số, và vẫn kích hoạt luật vị trí cầu nối cùng lượt kiểm `~/.hermes/plugins`. Thư mục `~/.hermes/plugins` (khi khác `$HERMES_HOME/plugins`) **không** nằm trong thứ tự quét chung của hồ sơ (plugin hợp lệ ngoài cầu nối có `name` đọc được sẽ không báo trùng nhầm), chỉ được kiểm riêng cho bản lạc của `libetech-ai-os-bridge` và đóng an toàn nếu không đọc được. **Khi chạy dưới quyền `root` (`euid == 0`, như tuyến `sudo`)**, tiến trình cha giữ nguyên văn mọi đường dẫn tuyệt đối (không `realpath`, không gỡ symlink hay tiêu `..` bằng quyền `root`), và với đường dẫn tương đối (`--plugin-scan-dir`, `--project-plugin-dir`, `--hermes-root`, `--hermes-profile`, `--backup-dir`) chỉ tiêu các thành phần `.`/`..` ở đầu so với `cwd` vật lý của bên gọi rồi giữ nguyên phần còn lại, để tiến trình con `python3 -I` đã hạ quyền xuống tài khoản Hermes không đặc quyền (`--hermes-user`, mặc định theo `--user-unit-owner` là `iptech`, không `strip()` khoảng trắng, tắt viết tắt cờ `allow_abbrev=False`) tự đi qua symlink và kiểm quyền đúng như Hermes; tiến trình cha chỉ đặt `privilege_dropped: true` sau khi kiểm chặt schema đến từng trường lồng nhau (allowlist cứng: `discovered`, `duplicates`, `scan_dirs`, `stray_root_bridge_copies`, `errors`/`warnings`, `artifacts_in_scan`, `canonical_scan_roots` tuyệt đối không `.`/`..` và khớp từng phần tử với `scan_dirs[].realpath`, bắt cả `RecursionError` khi giải mã JSON) và đối chiếu `resuid`/`resgid`/`groups` thật do tiến trình con báo về; khi chạy bằng user thường, giữ nguyên hành vi tại chỗ. Chỉ quét tối đa 2 tầng (`<root>/<tên>` hoặc `<root>/<nhóm>/<tên>`), không đi vào thư mục đã có manifest, và **bỏ qua ở mọi tầng** đúng các thư mục Hermes `caafe538` bỏ qua (tên bắt đầu và kết thúc bằng `__` không giới hạn độ dài — gồm cả `__`, `___`, `____`, `__pycache__`, `__cache__`, `__vendor__` — cùng 5 thư mục công cụ ngoài `.claude-plugin`, `.codex-plugin`, `.cursor-plugin`, `.devin-plugin`, `.kimi-plugin`); đọc đủ `plugin.yaml`, `plugin.yml` và `plugin.json`, kèm `VERSION` trong `__init__.py`. **Được nhận** (cho plugin ngoài cầu nối): `name` plain scalar có dấu cách, ký tự ngoài ASCII, hoặc bắt đầu bằng `?`/`:` khi ký tự kế tiếp không phải khoảng trắng (`?helper`, `:helper`), khoá có ngoặc kèm khoảng trắng sau `:` (`"name": tool`, `'name': tool`, `"version": ...`, `'version': ...`); `version` để trống / `""` / `null` (coi như không có phiên bản), chuỗi chỉ có khoảng trắng (`" "`), `true`/`false` (đọc thành `'True'`/`'False'` như Hermes), hoặc chuỗi plain như `2.0 (beta)`. *(Đã biết: `name: 123`, `name: yes` — Hermes đọc `int`/`True`, preflight đọc chuỗi; `version` dạng `yes`/`no`/`on`/`off`, `1.10`, `010`, `1:30`, `1.0e+3` — Hermes đổi kiểu, preflight giữ nguyên chuỗi; không chạm cầu nối.)* Định danh theo khoá của Hermes (`<nhóm>/<thư mục>` cho plugin tầng 2, `name` cho plugin tầng 1) để không báo nhầm các cặp bundled hợp lệ khác nhóm (như `image_gen/fal` và `video_gen/fal`). | Có từ 2 bản trở lên cùng khoá Hermes (`PREFLIGHT-PLUGIN-DUPLICATE`) — báo rõ danh sách bản và **bản nào sẽ thắng** theo `last-wins` của Hermes (các trường hợp ghi rõ `winner_determined: false` và `winner: null`: hai bản nằm khác nguồn/khác thư mục quét với tên thư mục plugin khác nhau, cặp có nhãn `custom` khác gốc, khác khoá Hermes, hoặc dùng `--precedence first-wins`; cảnh báo `PREFLIGHT-PRECEDENCE-UNSUPPORTED` được gắn khi truyền `--precedence first-wins` vì Hermes chỉ có `last-wins`); **đóng an toàn khi không hạ quyền hoặc không đọc/liệt kê được**: chạy bằng `root` nhưng không xác định được tài khoản Hermes không đặc quyền (`--hermes-user` rỗng/thiếu giá trị/có khoảng trắng hoặc ký tự điều khiển/không tồn tại/`root`/`uid 0`/bắt đầu bằng `-`), không hạ quyền được, tiến trình con quá hạn/trả đầu ra không UTF-8, hoặc đầu ra/trường lồng nhau/`canonical_scan_roots`/danh tính `resuid`/`resgid`/`groups` không khớp schema (`PREFLIGHT-HERMES-IDENTITY-UNVERIFIED`, chỉ in tên tài khoản, không im lặng xanh); mọi thư mục trong đường quét — gốc quét, thư mục nhóm, thư mục plugin có manifest, `~/.hermes/plugins` — không liệt kê hoặc không truy cập được, gồm cả mode `000`, `0111` (chỉ có quyền đi qua), `0444`, `0644`, `0400` (`PREFLIGHT-SCAN-DIR-UNREADABLE`, chỉ in đường dẫn); tệp manifest không đọc được (`PREFLIGHT-MANIFEST-UNREADABLE`, chỉ in đường dẫn, không in nội dung); tệp `__init__.py` không đọc được (`PREFLIGHT-PLUGIN-FILE-UNREADABLE`, chỉ in đường dẫn, vẫn trả JSON hợp lệ, không văng traceback); **giữ chặn chặt**: block/folded scalar (`>-`, `|`), anchor/alias (`&`, `*`), tag (`!!str`), nối dòng thụt lề, escape `\` trong ngoặc kép, khoá có ngoặc không có khoảng trắng sau `:` (`"name":tool`), khoá trùng (`name` lặp lại), thiếu `name` / `name: null` / `name` rỗng hoặc toàn khoảng trắng, flow mapping `{name: …}`, `version` dạng list (`[…]`) (`PREFLIGHT-PLUGIN-MANIFEST-INVALID`), hoặc trùng `plugin.yaml`+`plugin.yml` (`PREFLIGHT-PLUGIN-MANIFEST-AMBIGUOUS`); **luật chặt riêng cho `libetech-ai-os-bridge`**: phải khai `version` plain bắt đầu bằng chữ số và không chứa khoảng trắng (lệch `__init__.py` là `PREFLIGHT-PLUGIN-VERSION-MISMATCH`; `version` rỗng/`null`/`" "`/`true`/`false`/`2.0 (beta)` đều đỏ `PREFLIGHT-PLUGIN-MANIFEST-INVALID`), xuất hiện từ 2 nơi trở lên là `PREFLIGHT-PLUGIN-DUPLICATE`, bản đơn lẻ đặt sai `$HERMES_HOME/plugins/libetech-ai-os-bridge` hoặc bản lạc trong `~/.hermes/plugins` là `PREFLIGHT-BRIDGE-NONCANONICAL`; ở `--mode install`, cầu nối đã tồn tại dưới bất kỳ tên thư mục nào hoặc ở `~/.hermes/plugins` (`PREFLIGHT-PLUGIN-ALREADY-EXISTS`). Thư mục quét tuỳ chọn không tồn tại không bị tính là lỗi. |
| **(b) `release.env` khớp gói (digest và version)** | Tính lại `treeSha256` từ `deploy/BUNDLE-MANIFEST.json`, so với `package.json` (`version`), kiểm hash mọi tệp liệt kê trong gói và không có tệp lạ/symlink/bytecode, kiểm `bot-plugin/plugin.yaml` khớp `bot-plugin/__init__.py`. Đối chiếu `release.env` (chỉ đọc khoá allowlist không bí mật) và đối chiếu chéo với `--expected-digest` từ biên nhận phát hành. | Tệp gói lệch hash hoặc phiên bản (`PREFLIGHT-BUNDLE-INVALID`, `PREFLIGHT-BUNDLE-VERSION-MISMATCH`); `release.env` vắng/symlink/world-writable/sai cú pháp (`PREFLIGHT-RELEASE-ENV-*`); digest (`LIBETECH_BUILD_DIGEST` / `LIBETECH_BUNDLE_TREE_SHA256`) lệch `treeSha256` hoặc `--expected-digest` (`PREFLIGHT-RELEASE-DIGEST-MISMATCH`); phiên bản (`LIBETECH_RELEASE_VERSION` / `RELEASE_VERSION`) lệch `package.json` (`PREFLIGHT-RELEASE-VERSION-MISMATCH`); `LIBETECH_PLUGIN_VERSION` (nếu có) lệch plugin của gói (`PREFLIGHT-RELEASE-PLUGIN-VERSION-MISMATCH`); `--archive` (nếu có) lệch `LIBETECH_ARCHIVE_SHA256` (`PREFLIGHT-ARCHIVE-SHA-MISMATCH`). |
| **(c) Sổ migration (`schema_migrations`)** | Kiểm tập `migrations/*.sql` của gói (không trùng số, liên tục từ `001`, mọi migration từ `013` có tệp đối ứng trong `migrations/rollback/`, khớp `BUNDLE-MANIFEST.json`). Ở chế độ nâng bản, đọc chỉ-đọc (`BEGIN READ ONLY` + `default_transaction_read_only=on`) bảng `public.schema_migrations` qua `psql` (mật khẩu chỉ đi qua biến môi trường, hỗ trợ cả query `?host=&port=`, không đưa bí mật lên `argv`). | Gói thiếu rollback từ `013`, trùng số hoặc khuyết số (`PREFLIGHT-MIGRATION-*`); thiếu cấu hình kết nối CSDL khi nâng bản (`PREFLIGHT-LEDGER-DB-REQUIRED`); thiếu bảng `schema_migrations` (`PREFLIGHT-LEDGER-TABLE-MISSING`); CSDL có phiên bản đi trước gói (`PREFLIGHT-LEDGER-UNKNOWN-APPLIED`); CSDL khuyết phiên bản ở giữa (`PREFLIGHT-LEDGER-GAP`); mốc cao nhất khác `--expected-schema-max` (`PREFLIGHT-LEDGER-UNEXPECTED-STATE`). |
| **(d) Unit chạy bằng user nào** | Đọc mọi `libetech-*.service` cùng toàn bộ chuỗi drop-in systemd (`service.d/*.conf`, drop-in theo tiền tố như `libetech-.service.d/*.conf`, và `<unit>.service.d/*.conf`) trong `/etc/systemd/system` và `/home/iptech/.config/systemd/user` (và mẫu `deploy/libetech-ai-os.service` ở chế độ cài mới). Báo rõ phạm vi (`system` / `user`) và `effective_user` của từng unit. | Thư mục unit không đọc được hoặc đường dẫn chỉ định không tồn tại (`PREFLIGHT-UNIT-DIR-UNREADABLE`, `PREFLIGHT-UNIT-DIR-MISSING`); unit/drop-in không đọc được (`PREFLIGHT-UNIT-UNREADABLE`); bất kỳ system unit nào thiếu `User=` hoặc chạy bằng `root`/`0`, kể cả do `service.d/` hay drop-in tiền tố ghi đè (`PREFLIGHT-UNIT-RUNS-AS-ROOT`); unit `--user` khai `User=`/`Group=` (`PREFLIGHT-USER-UNIT-INVALID-DIRECTIVE`); cùng tên unit tồn tại ở cả system lẫn user (`PREFLIGHT-UNIT-DUPLICATE-SCOPE`); user thực tế khác `--expected-web-user` hoặc `--expected-unit-user` (`PREFLIGHT-UNIT-USER-MISMATCH`). |
| **(e) Thư mục sao lưu nằm ngoài đường quét** | Chuẩn hoá đường dẫn thật (`realpath`, đi qua symlink) của mọi `--backup-dir` so với mọi thư mục Hermes quét; đồng thời quét 2 tầng đầu của các thư mục Hermes tìm dấu vết sao lưu (`*.bak*`, `*backup*`, `*.old*`, `*.orig*`, `*.prev*`, `*.disabled*`, `*.tar.gz`, `*.zip`, `*~`). | `--backup-dir` nằm trong hoặc trùng đường quét (`PREFLIGHT-BACKUP-INSIDE-SCAN-DIR`); `--backup-dir` bao trùm đường quét (`PREFLIGHT-BACKUP-CONTAINS-SCAN-DIR`); thiếu `--backup-dir` ở chế độ nâng bản (`PREFLIGHT-BACKUP-DIR-MISSING`); có tệp/thư mục dạng sao lưu nằm ngay trong đường quét Hermes (`PREFLIGHT-BACKUP-ARTIFACT-IN-SCAN-DIR`). |

## 2 · Quy ước và nguồn gốc tệp `release.env` (không chứa bí mật)

- **Ai tạo và căn cứ nào:** người vận hành (Codex) tạo hoặc cập nhật tệp `release.env` trên `d1-ai1` từ **biên nhận phát hành đã duyệt** (`docs/DELIVERY-02x` / đầu ra `sourceTree` và `version` của `scripts/package-release.py` do phiên đóng gói ghi lại) — **không** tự chép giá trị từ bên cạnh gói chưa xác minh. Khi chạy `preflight.py`, truyền kèm `--expected-digest <treeSha256 từ biên nhận>` để neo độc lập cả tệp `release.env` lẫn gói vừa giải nén vào cùng một mốc duyệt (chi tiết chờ xác nhận: `OQ-64` trong `docs/OPEN-QUESTIONS.md`).
- **Quyền và nội dung:** đặt cạnh cấu hình bản cài (quyền `0600` hoặc `0640`, không symlink, không world-writable), chỉ chứa metadata không bí mật của bản phát hành đích:

```dotenv
LIBETECH_RELEASE_VERSION=0.9.8
LIBETECH_BUILD_DIGEST=<64 chữ số hex thường = treeSha256 của gói>
LIBETECH_PLUGIN_VERSION=0.3.6
```

Có thể kèm `SOURCE_SHA=<40 hex>` hoặc `LIBETECH_ARCHIVE_SHA256=<64 hex>`. **Tuyệt đối không đặt** `DATABASE_URL`, mật khẩu, token Telegram, khoá cầu nối hay mã nhóm trong `release.env`. Kịch bản `preflight.py` chỉ đọc các khoá nằm trong danh sách allowlist ở trên và không bao giờ in giá trị bí mật hay dòng gốc khi báo lỗi.

## 3 · Cách chạy trước khi nâng bản trên d1-ai1

1. Giải nén gói phát hành vào thư mục mới và kiểm độc lập SHA-256 của tệp nén (`shasum -a 256`) cùng `python3 deploy/verify-bundle.py <thư mục gói>`.
2. Đặt thư mục sao lưu **ngoài mọi thư mục Hermes** (khuyến nghị: `/home/iptech/.local/share/libetech-ai-os/backups` ở tuyến user `iptech`, hoặc `/var/lib/libetech-ai-os/backups` ở tuyến root `libetech-os`).
3. Chạy kiểm trước khi nâng bản (thay đường dẫn, `<treeSha256 từ biên nhận>` và mốc `--expected-schema-max` theo đúng đợt):

```bash
PREFLIGHT_DATABASE_URL="$MIGRATION_DATABASE_URL" \
python3 -I <thư mục gói>/deploy/preflight.py \
  --mode upgrade \
  --bundle <thư mục gói> \
  --release-env /home/iptech/.local/share/libetech-ai-os/config/release.env \
  --expected-digest <treeSha256 từ biên nhận DELIVERY đã duyệt> \
  --backup-dir /home/iptech/.local/share/libetech-ai-os/backups \
  --expected-web-user iptech \
  --expected-schema-max 032
```

- Nếu có thêm thư mục plugin cấp dự án, truyền `--project-plugin-dir <đường dẫn>`. Nếu ghi đè danh sách quét bằng `--plugin-scan-dir <đường dẫn>`, các đường dẫn khớp `bundled`/`user` (kể cả qua symlink) vẫn giữ danh tính nguồn, được xếp theo đúng hạng `bundled < user < project` bất kể thứ tự tham số và vẫn bật luật vị trí cầu nối + quét `~/.hermes/plugins`. Khi hai bản trùng nằm ở cặp thư mục khác gốc có nhãn `custom` hoặc khác tên thư mục plugin, preflight vẫn chặn và ghi `winner_determined: false`, `winner: null`. Cờ `--precedence first-wins` chỉ giữ để tương thích lệnh cũ (Hermes không có luật `first-wins`): preflight gắn cảnh báo `PREFLIGHT-PRECEDENCE-UNSUPPORTED`, trả `winner_determined: false`, `winner: null`, và vẫn chặn đỏ nếu có bản trùng.
- Nếu kết quả trả `"ok": false` (mã thoát `1`): **dừng ngay**, xử lý đúng mã lỗi (ví dụ di chuyển bản sao lưu plugin ra khỏi đường quét Hermes sang `--backup-dir`), rồi chạy lại tới khi `"ok": true` (mã thoát `0`).

## 4 · Cài mới trên tuyến `install-d1.sh` (có `sudo`) và tuyến `install-user.py` (không `sudo`)

### 4.1 · Tuyến có `sudo`: tự động chạy trong `deploy/install-d1.sh`

`deploy/install-d1.sh` tự chạy `python3 -I "$snap/deploy/preflight.py"` từ bản chụp chỉ-root `$snap` ngay sau khi kiểm chữ ký cây gói `check_bundle "$snap"` và **trước mọi thay đổi hệ thống** (`apt-get`, `useradd`, `install -d`, `pg_createcluster`, `pg_restore`). Bộ cài truyền `--hermes-user="$hermes_user"` (`iptech`, dùng chung biến với lệnh `runuser -u "$hermes_user"` gọi Hermes ở cuối kịch bản). Khi `preflight.py` chạy dưới UID `0`, tiến trình cha giữ nguyên văn đường dẫn tuyệt đối (chỉ tiêu `.`/`..` ở đầu đường tương đối theo `cwd` vật lý, không gỡ symlink bằng quyền `root`) rồi chạy riêng phần kiểm plugin trong tiến trình con `python3 -I` mang đúng UID/GID và nhóm phụ của `iptech` (đọc mã kịch bản qua `stdin`, `cwd=/`, không truyền bí mật hay `release.env`, không đòi `iptech` phải đọc được `$snap` chỉ-root), kiểm chặt schema đến từng trường lồng nhau cùng `resuid`/`resgid`/`groups` thật do tiến trình con báo về trước khi xác nhận `privilege_dropped: true`, để phát hiện đúng mọi thư mục/tệp mà Hermes không đọc được (`000`, `0111`, `0444`, `0750 root:root`, symlink xuyên thư mục chỉ-root, tệp chỉ-root). Nếu không hạ quyền được, tài khoản Hermes không hợp lệ hoặc đầu ra tiến trình con sai schema/quá hạn, preflight báo đỏ `PREFLIGHT-HERMES-IDENTITY-UNVERIFIED` và bộ cài dừng ngay, không tạo bất kỳ tệp hay CSDL nào.

- Nếu người vận hành có tệp `release.env`, truyền `LIBETECH_RELEASE_ENV=<đường dẫn>` qua `sudo`; nếu thay đường sao lưu mặc định (`/var/lib/libetech-ai-os/backups`), truyền `LIBETECH_BACKUP_DIR=<đường dẫn>`.

### 4.2 · Tuyến không `sudo` (`deploy/install-user.py` chạy bằng `iptech`)

`deploy/install-user.py` **không** tự gọi `deploy/preflight.py` (chỉ kiểm phần `inspect()` cơ bản của chính nó). Vì vậy, trước khi chạy `python3 deploy/install-user.py --inspect-only <tệp archive>` và trước khi chạy `python3 deploy/install-user.py <tệp archive>`, người vận hành **bắt buộc** chạy kiểm trước bằng `preflight.py --mode install`:

```bash
LIBETECH_ARCHIVE_SHA256="<sha256 của tệp archive từ biên nhận>" \
python3 -I <thư mục gói>/deploy/preflight.py \
  --mode install \
  --bundle <thư mục gói> \
  --expected-digest <treeSha256 từ biên nhận DELIVERY đã duyệt> \
  --archive <tệp archive pilot> \
  --backup-dir /home/iptech/.local/share/libetech-ai-os/backups \
  --user-unit-owner iptech
```

- Nếu đã chuẩn bị sẵn `release.env`, truyền thêm `--release-env <đường dẫn>`.
- Không truyền `--expected-web-user iptech` ở `--mode install`, vì chế độ cài mới luôn kiểm mẫu system unit `deploy/libetech-ai-os.service` trong gói (`User=libetech-os`); cờ `--user-unit-owner iptech` kiểm phạm vi `systemd --user` của `iptech`, đồng thời vẫn quét cả `/etc/systemd/system` và `/home/iptech/.config/systemd/user` để chặn unit sẵn có, unit chạy `root` hoặc trùng phạm vi.
- Chỉ được chạy tiếp `deploy/install-user.py` khi lệnh trên trả mã thoát `0` (`"ok": true`). Nếu trả khác `0` (ví dụ phát hiện bản cầu nối tồn tại dưới tên thư mục khác hoặc tệp sao lưu sót trong đường quét Hermes), **dừng ngay** và xử lý trước khi cài.

## 5 · Bắt buộc sau mỗi lần nâng plugin: thử một lệnh Telegram thật

> **QUY TẮC BẮT BUỘC — `/api/health` và SHA-256 tệp trên đĩa KHÔNG ĐỦ.**

Một tệp plugin trên đĩa khớp SHA-256 và `/api/health` trả `ready` **không chứng minh** gateway đang nạp đúng phiên bản plugin mới trong bộ nhớ (bản sao trùng tên ở đường quét khác hoặc lỗi nạp nóng có thể giữ bản cũ chạy ngầm, đúng như sự cố 27–28/11/2026).

Sau **mỗi lần nâng plugin và khởi động lại gateway** (ngoài giờ, khi có lời Chairman), người vận hành **bắt buộc** phải thực hiện đủ 3 bước sau trước khi kết luận nâng plugin đạt:

1. **Chạy lại kiểm plugin** (xác nhận không còn bản trùng tên hay tệp sao lưu sót trong đường quét Hermes).
2. **Kiểm tra gateway đủ hồ sơ kết nối** (`20/20` bot, không có traceback mới của plugin).
3. **Thử tối thiểu một lệnh Telegram thật** bằng tài khoản đã liên kết trong phạm vi được duyệt (ví dụ `/libetech_check` ở tin riêng hoặc nhóm thử được phép; không gửi vào nhóm sản xuất ngoài phạm vi duyệt), ghi lại thời điểm, hành vi/mẫu trả lời đặc trưng của phiên bản mới (để phân biệt được với bản cũ) và đối chiếu dấu vết tương ứng phía AI OS. Chỉ khi lệnh Telegram thật xác nhận đúng hành vi phiên bản mới mới được ghi đã kiểm sau nâng plugin.

### Tra cứu quyết định · 20/12/2026

Về căn cứ lập và kiểm thông tin bản phát hành ở mục 2, xem [OQ-64](OPEN-QUESTIONS.md#oq-64). Việc chốt nguồn và định dạng còn [chờ xác nhận](SO-YEU-CAU-THIET-KE.md#cau-mo).
