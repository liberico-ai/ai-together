import { authenticatedPrincipal } from './auth';
import type { Database } from './db';
import { readHealthIntegrations } from './health-status';
import { failure, success } from './http';
import { OpsStatusService } from './ops-status';
import { APP_VERSION } from './version';

export async function handleOpsStatus(request: Request, db: Database, opts: { now?: Date } = {}): Promise<Response> {
  try {
    const principal = await authenticatedPrincipal(request);
    const [evaluation, integrations] = await Promise.all([
      new OpsStatusService(db).snapshot(principal, { now: opts.now }),
      readHealthIntegrations(),
    ]);
    return success({
      ...evaluation,
      selfReportedWebConfig: {
        version: APP_VERSION,
        storage: process.env.DATABASE_URL ? 'postgresql-server' : 'local-persistent-pglite',
        synthetic: process.env.LIBETECH_DEMO === '1',
        integrations,
      },
    });
  } catch (error) {
    return failure(error);
  }
}
