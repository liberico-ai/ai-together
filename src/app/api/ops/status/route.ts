import { database } from '@/server/db';
import { handleOpsStatus } from '@/server/ops-http';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET(request: Request) {
  return handleOpsStatus(request, await database());
}
