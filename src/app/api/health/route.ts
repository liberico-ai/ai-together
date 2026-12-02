import { database } from '@/server/db';
import { handleHealth } from '@/server/health-status';

export const dynamic = 'force-dynamic';

export async function GET(request: Request) {
  return handleHealth(request, database);
}
