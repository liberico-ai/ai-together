import {z} from 'zod';
import {authenticatedPrincipal,checkOrigin} from '@/server/auth';
import {database} from '@/server/db';
import {body,failure,success} from '@/server/http';
import {Commitments} from '@/server/pm-commitments';
import {configuration} from '@/server/pm-digest';
import {invariant} from '@/server/errors';

export const runtime='nodejs';
export const dynamic='force-dynamic';

export async function GET(request:Request){
  try{
    const user=await authenticatedPrincipal(request);
    const project=z.uuid().parse(new URL(request.url).searchParams.get('project'));
    const rows=await new Commitments(await database()).list(user,project);
    const {routes}=await configuration(user.tenantId);
    const lead=Object.values(routes).some(r=>r.projects.includes(project)&&r.lead===user.id);
    return success({rows,lead,enabled:lead&&process.env.LIBETECH_PM_COMMITMENT_IMPORT==='1'});
  }catch(error){return failure(error);}
}

export async function POST(request:Request){
  try{
    const user=await authenticatedPrincipal(request);
    checkOrigin(request);
    const raw=await body(request);
    const {project}=z.object({project:z.uuid()}).parse(raw);
    const {routes}=await configuration(user.tenantId);
    invariant(Object.values(routes).some(r=>r.projects.includes(project)&&r.lead===user.id),
      'SCOPE_DENIED','Chỉ người điều phối của dự án được nhập.',403);
    invariant(raw.expected===undefined||process.env.LIBETECH_PM_COMMITMENT_IMPORT==='1',
      'IMPORT_DISABLED','Chức năng ghi đang tắt. Chỉ được xem trước.',403);
    return success(await new Commitments(await database()).import(user,raw,request.headers.get('Idempotency-Key')??'',routes));
  }catch(error){return failure(error);}
}
