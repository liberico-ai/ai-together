import { redirect } from 'next/navigation';
import { OpsStatusView } from '@/components/ops-status';
import { database } from '@/server/db';
import { AppError } from '@/server/errors';
import { readHealthIntegrations } from '@/server/health-status';
import { canViewOpsStatus, OpsStatusService } from '@/server/ops-status';
import { pagePrincipal } from '@/server/page-session';
import { APP_VERSION } from '@/server/version';

export const dynamic = 'force-dynamic';

export default async function OpsStatusPage() {
  let principal;
  try {
    principal = await pagePrincipal();
  } catch (error) {
    if (error instanceof AppError && error.status === 401) redirect('/login');
    return (
      <main className="failure">
        <h1>Chưa mở được trạng thái vận hành</h1>
        <p>Cần phiên đăng nhập hợp lệ để truy cập trang vận hành.</p>
        <a href="/">Về trang chính</a>
      </main>
    );
  }

  if (!canViewOpsStatus(principal)) {
    return (
      <main className="failure">
        <h1>Không đủ quyền xem trạng thái vận hành</h1>
        <p>Màn hình «Vận hành › Trạng thái» chỉ mở cho quản trị tài khoản hoặc BoM Tech.</p>
        <a href="/">Về trang chính</a>
      </main>
    );
  }

  try {
    const [evaluation, integrations] = await Promise.all([
      new OpsStatusService(await database()).snapshot(principal),
      readHealthIntegrations(),
    ]);
    return (
      <OpsStatusView
        initial={{
          ...evaluation,
          selfReportedWebConfig: {
            version: APP_VERSION,
            storage: process.env.DATABASE_URL ? 'postgresql-server' : 'local-persistent-pglite',
            synthetic: process.env.LIBETECH_DEMO === '1',
            integrations,
          },
        }}
      />
    );
  } catch {
    return (
      <main className="failure">
        <h1>Chưa đọc được bảng quan sát vận hành</h1>
        <p>Kiểm tra kết nối CSDL và migration 033. Không suy ra trạng thái xanh khi thiếu dữ liệu quan sát.</p>
        <a href="/">Về trang chính</a>
      </main>
    );
  }
}
