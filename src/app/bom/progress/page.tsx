import {handoverView} from '@/server/pm-digest';
import {vnParts} from '@/server/meeting-times';
import {cookies} from 'next/headers';
import {redirect} from 'next/navigation';
import {identityService,SESSION_COOKIE} from '@/server/identity';
import {database} from '@/server/db';
import {AppError} from '@/server/errors';
import {ProgressService} from '@/server/bom-progress';
import {ProgressWorkspace} from '@/components/bom-progress';

export const dynamic='force-dynamic';
export default async function ProgressPage(){
  try{
    const identity=identityService();
    const user=await identity.session((await cookies()).get(SESSION_COOKIE)?.value);
    const rows=await new ProgressService(await database()).list(user);
    if(!rows.length)return <main className="failure"><h1>Chưa có việc trong phạm vi được cấp</h1>
      <p>Cần ghế BoM đang hoạt động của dự án, tài khoản đã ghép Telegram và đúng lô nhập.</p><a href="/bom">Về BoM</a></main>;
    const ids=new Set(rows.flatMap(r=>[r.assignee,...r.reviewers,...r.history.map(h=>h.actor)]));
    const people=(await identity.directory(user)).filter(p=>ids.has(p.id)).map(({id,name})=>({id,name}));
    const handover=await handoverView(identity,rows).catch(()=>null);
    return <ProgressWorkspace handover={handover} today={vnParts(new Date()).date} initial={rows} people={people} viewer={user.id}/>;
  }catch(error){
    if(error instanceof AppError&&error.status===401)redirect('/login');
    return <main className="failure"><h1>Chưa mở được sổ xác nhận</h1>
      <p>{error instanceof AppError?error.message:'Chưa đọc được dữ liệu. Hãy thử lại.'}</p><a href="/">Về trang chủ</a></main>;
  }
}
