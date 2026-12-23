import {pooledDatabase} from '../src/server/db';
import {IdentityService} from '../src/server/identity';
import {configuration,planDigests,pmWindow,queueDigests} from '../src/server/pm-digest';

async function main(){
  const args=process.argv.slice(2),mode=args[0]??'--preview';
  const {DATABASE_URL,IDENTITY_DATABASE_URL,LIBETECH_TENANT_ID,LIBETECH_PM_SEND}=process.env;
  if(args.length>1||!['--preview','--queue','--status'].includes(mode)||!DATABASE_URL||!IDENTITY_DATABASE_URL||
    !LIBETECH_TENANT_ID||process.env.LIBETECH_DEMO==='1')throw Error('PM_CONFIG');
  const now=new Date();
  if(mode==='--queue'&&(LIBETECH_PM_SEND!=='1'||!pmWindow(now)))throw Error('PM_DISABLED');
  const web=pooledDatabase(DATABASE_URL,true),auth=pooledDatabase(IDENTITY_DATABASE_URL,true);
  try{
    const identity=new IdentityService(auth,LIBETECH_TENANT_ID);
    if(mode==='--status'){
      const counts=await identity.scope(async tx=>(await tx.query(`SELECT payload->'params'->>'bu' bu, state, last_error_code, count(*)::int n
       FROM outbox_messages WHERE template='pm.digest' AND created_at>=now()-interval '7 days'
       GROUP BY 1,2,3 ORDER BY 1,2`)).rows);
      console.log(JSON.stringify({event:'pm_status',counts}));return;
    }
    const run=await planDigests(web,identity,now,await configuration(identity.tenantId));
    const counts=mode==='--queue'?await queueDigests(identity,run,new Date()):{queued:0};
    const summaries=run.notes.filter(n=>n.params.stats).map(n=>({bu:n.bu,stats:n.params.stats,privateDigests:run.notes.filter(a=>a.bu===n.bu).length}));
    console.log(JSON.stringify({event:'pm_run',mode,summaries,held:run.held,reasons:run.reasons,unreachable:run.unreachable,...counts}));
    if(run.held.length||run.unreachable)process.exitCode=1;
  }finally{await Promise.all([web.close(),auth.close()]);}
}
main().catch(()=>{console.error(JSON.stringify({event:'pm_failed'}));process.exitCode=1;});
