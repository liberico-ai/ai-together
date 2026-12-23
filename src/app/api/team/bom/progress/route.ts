import {authenticatedPrincipal,checkOrigin} from '@/server/auth';
import {database} from '@/server/db';
import {body,failure,success} from '@/server/http';
import {ProgressService} from '@/server/bom-progress';

export const runtime='nodejs';
export const dynamic='force-dynamic';

export async function GET(request:Request){
  try{
    const user=await authenticatedPrincipal(request);
    return success(await new ProgressService(await database()).list(user));
  }catch(error){return failure(error);}
}

export async function POST(request:Request){
  try{
    const user=await authenticatedPrincipal(request);
    checkOrigin(request);
    return success(await new ProgressService(await database()).command(user,await body(request),request.headers.get('Idempotency-Key')??''));
  }catch(error){return failure(error);}
}
