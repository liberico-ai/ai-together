'use client';

import {CommitmentPanel} from './pm-commitments';
import {lbrosCard} from './lbros-card';
import {useRef,useState,type FormEvent} from 'react';
import type {ProgressItem,ReviewCommand} from '@/server/bom-progress';
import {vnParts} from '../server/meeting-times';
import {assess,recommendations,summarize} from '../server/pm-insights';
import {api} from './api';
import css from './bom-progress.module.css';

import type {HandoverView} from '../server/pm-handover';

type Person={id:string;name:string};
type Props={handover?:HandoverView|null;initial:ProgressItem[];people:Person[];viewer:string;today?:string};
const day=(s:string|null)=>s?s.split('-').reverse().join('/'):'Chưa có hạn';
const time=(s:string)=>new Date(s).toLocaleString('vi-VN',{timeZone:'Asia/Ho_Chi_Minh'});
const states={planned:'Kế hoạch',doing:'Đang làm',blocked:'Đang vướng',review:'Chờ nghiệm thu',done:'Đã nghiệm thu'};
const steps={start:'Bắt đầu',implement:'Thực hiện',test:'Kiểm thử',deliver:'Bàn giao',reconcile:'Đối chiếu',wait:'Chờ đầu vào',stop_proposed:'Đề nghị dừng'};
const reasons={dependency:'Chờ đầu vào',decision:'Chờ quyết định',scope:'Phạm vi chưa rõ',hold:'Tạm hoãn',version:'Sai phiên bản',evidence:'Thiếu bằng chứng',authority:'Sai thẩm quyền',assignment:'Cần phân công lại'};
const endpoint='/api/team/bom/progress';
const cardUrl=(code:string)=>lbrosCard(code);
const stage=(r:ProgressItem)=>r.state==='done'&&!r.external&&!(r.handoff?.techOK&&r.handoff.businessOK)?'Kiểm hồ sơ hoàn tất':r.card?'Theo thẻ LBROS':r.external?'Cần mã LBROS':r.handoff&&r.state==='review'?r.handoff.techOK?'Chờ duyệt đầu ra':'Chờ duyệt kỹ thuật':states[r.state];
const tabs={all:'Tất cả',focus:'Ưu tiên',missing:'Thiếu hạn',cards:'Chờ mã LBROS',accept:'Cần kiểm',closed:'Đủ hai chữ ký',
  late:'Quá hạn',today:'Đến hạn',blocked:'Vướng',stale:'Lâu chưa cập nhật',owner:'Rà người nhận',linked:'Theo LBROS'};
const metrics=['late','today','blocked','stale','owner','linked'] as const;
type Tab=keyof typeof tabs;
export function matches(r:ProgressItem,filter:Tab,today=vnParts(new Date()).date){
  const {flags,action}=assess(r,today);
  switch(filter){
    case 'focus':return r.priority&&action==='owner';
    case 'cards':return flags.has('card');
    case 'accept':return flags.has('review')||flags.has('evidence');
    case 'closed':return flags.has('done');
    case 'all':return true;
    default:return flags.has(filter);
  }
}
function summary(c:ReviewCommand){
  switch(c.action){
    case 'progress':return states[c.state]+' · '+steps[c.next]+' · '+(c.due?day(c.due):reasons[c.reason!]);
    case 'link':return 'Gắn '+c.card;
    case 'handoff':return 'Trình nghiệm thu · '+c.artifact.sha.slice(0,12);
    case 'return':return 'Trả lại · '+reasons[c.reason];
    case 'accept':return c.stage==='technical'?'Đạt kỹ thuật':'Đạt đầu ra';
  }
}

export function ProgressWorkspace({initial,people,viewer,handover,today=vnParts(new Date()).date}:Props){
  const [rows,setRows]=useState(initial),[bu,setBu]=useState(initial[0]?.bu??'');
  const [filter,setFilter]=useState<keyof typeof tabs>('all'),[q,search]=useState('');
  const [current,select]=useState(initial[0]?.id),[busy,setBusy]=useState(false);
  const [error,setError]=useState(''),[receipt,setReceipt]=useState('');
  const retry=useRef({body:'',key:''});
  const name=(id:string|null)=>people.find(p=>p.id===id)?.name??'Chưa xác định';
  const scoped=rows.filter(r=>r.bu===bu);
  const pm=summarize(scoped,today);
  const ordered=pm.items.map(i=>i.row);
  const list=ordered.filter(r=>matches(r,filter,today)&&(/^\d+$/.test(q.trim())?r.stt===Number(q):
    [r.title,r.code,name(r.assignee),r.card??''].join(' ').toLowerCase().includes(q.trim().toLowerCase())));
  const selected=list.find(r=>r.id===current)??list[0];
  function switchTo(id:string){select(id);setError('');setReceipt('');}
  async function submit(payload:Record<string,unknown>){
    if(busy||!selected)return;
    setBusy(true);setError('');setReceipt('');
    const body=JSON.stringify({workId:selected.id,expectedVersion:selected.version,snapshot:selected.snapshot,confirmed:true,...payload});
    if(body!==retry.current.body)retry.current={body,key:crypto.randomUUID()};
    try{
      const result=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':retry.current.key},
        body,signal:AbortSignal.timeout(20000),cache:'no-store'});
      const response=await result.json();
      if(!result.ok)throw new Error(response.error?.message??'Chưa ghi được. Tải lại sổ để kiểm tra.');
      setReceipt('Đã ghi '+selected.code+' · v'+response.data.version+' · Biên nhận '+response.data.receiptId);
      const fresh=await api<ProgressItem[]>(endpoint,undefined,'GET',{timeoutMs:20000});
      setRows(fresh);select(selected.id);setFilter('all');search('');
    }catch(e){setError(e instanceof Error&&e.name!=='TimeoutError'?e.message:'Chưa rõ kết quả. Tải lại hoặc gửi lại cùng nội dung.');}
    finally{setBusy(false);}
  }
  return <main className={css.page}>
    <header><a href="/">← Không gian làm việc</a><a href="/bom">Chia lại việc · 3/3</a></header>
    <h1>Tiến độ và nghiệm thu BoM</h1>
    <p>Chọn BU để rà từng việc. Việc nội bộ cập nhật tại đây. Việc BU nghiệm thu chỉ gắn mã và mở thẻ LBROS.</p>
    <nav aria-label="Chọn BU">{[...new Set(rows.map(r=>r.bu))].map(x=><button key={x} disabled={busy} aria-pressed={bu===x}
      onClick={()=>{setBu(x);setFilter('all');search('');switchTo('');}}>{x}</button>)}</nav>
    {[...new Set(scoped.map(r=>r.project))].map(project=><section className={css.pm} key={project}>
      <small>{bu} · {scoped.filter(r=>r.project===project).map(r=>r.code).slice(0,2).join(' · ')}</small>
      <CommitmentPanel project={project} today={today}/>
    </section>)}
    <section className={css.pm} aria-label="Điều phối AI PM">
      <small>AiTogether · AI PM · {day(today)} · giờ Việt Nam</small>
      <h2>{bu} · {pm.total} việc trong quyền xem</h2>
      {scoped.some(r=>!r.domain)&&<p className={css.warn}>Miền báo cáo chưa xác nhận. Đây là danh sách theo BU của lô nhập. Bot đang giữ tin nhắc của BU này.</p>}
      {bu==='IBS HI'&&handover===null&&<p className={css.warn}>Chưa xác minh được tuyến bàn giao. Kiểm lại cấu hình trước khi chuyển việc.</p>}
      {bu==='IBS HI'&&handover&&scoped.some(r=>r.project===handover.project&&r.domain==='IBS_HI'&&r.code===handover.pilot)&&
        <section aria-label="Bàn giao dự án" className={css.info}>
          <strong>{handover.lead} điều phối và nhận báo cáo · {handover.support} hỗ trợ {handover.worker}</strong>
          <p>{handover.pilot} · {!handover.assigned?'Chờ phiếu được duyệt 3/3':handover.confirmed?
            'Đã chuyển và xác nhận người làm. Đối chiếu từng việc tiếp theo.':'Đã chuyển 3/3. Chờ chốt người làm và mốc tiếp theo.'}</p>
          {!handover.eligible&&<p>Cần quyền kỹ sư tại dự án cho {handover.worker} trước khi giao việc.</p>}
          {!handover.linked&&<p>{handover.worker} cần tự ghép Telegram. Khi chưa gửi được, {handover.lead} nhận cảnh báo.</p>}
          <p>Còn {handover.remaining} việc mở đứng tên đầu mối cũ cần rà. Giữ riêng việc đã báo xong để kiểm bằng chứng.</p>
          <small>Trạng thái lúc mở trang · <a href="/bom/progress">Cập nhật</a> · <a href="/bom">Mở phiếu 3/3</a></small>
        </section>}
      <div className={css.metrics}>{metrics.map(k=><button key={k} disabled={busy} aria-pressed={filter===k}
        onClick={()=>{setFilter(k);search('');switchTo('');}}>
        <b>{pm.count(k)}</b>{tabs[k]}</button>)}</div>
      <p>{pm.count('evidence')} cần đối chiếu bằng chứng · {pm.count('review')} đang trình duyệt · {pm.count('done')} đủ hai chữ ký.</p>
      <small>Một việc có thể xuất hiện ở nhiều bộ lọc. Hạn và trạng thái của thẻ đã gắn chỉ xem tại LBROS.</small>
      {pm.pressure.map(([id,n])=><p key={id}>{name(id)} có {n} việc quá hạn cần xử lý. BoM cân nhắc đổi thứ tự hoặc chia lại qua phiếu 3/3.</p>)}
      <h3>BoM nên xem trước</h3>
      {pm.actions.slice(0,3).map(({row,recipient,action,flags,due})=>
        <button className={css.advice} key={row.id} disabled={busy} onClick={()=>{setFilter('all');search('');switchTo(row.id);}}>
          <strong>STT {row.stt} · {recipient?name(recipient):'BoM'}{flags.has('late')?' · quá hạn '+day(due):''}</strong>
          <span>{recommendations[action!]}</span>
        </button>)}
      {!pm.actions.length&&<p>Hiện chưa có đề xuất điều phối.</p>}
    </section>
    <div className={css.filters}>{(Object.keys(tabs) as Tab[]).filter(t=>!metrics.some(k=>k===t)).map(t=>
      <button key={t} disabled={busy} aria-pressed={filter===t} onClick={()=>{setFilter(t);search('');switchTo('');}}>
        {tabs[t]} · {scoped.filter(r=>matches(r,t,today)).length}</button>)}</div>
    {receipt&&<p role="status" className={css.success}>{receipt}</p>}
    {error&&<p role="alert" className={css.warn}>{error} <a href="/bom/progress">Tải lại</a></p>}
    <div className={css.split}><aside>
      <label>Tìm việc<input type="search" value={q} disabled={busy} onChange={e=>{search(e.target.value);switchTo('');}} placeholder="STT, mã, tên hoặc người nhận"/></label>
      <div className={css.list}>{list.map(r=><button key={r.id} disabled={busy} aria-current={selected.id===r.id}
        onClick={()=>switchTo(r.id)}><small>STT {r.stt} · {r.code}</small><strong>{r.title}</strong>
        <span>{name(r.assignee)} · {stage(r)}</span></button>)}
      {!list.length&&<p>Không có việc khớp bộ lọc.</p>}</div></aside>
      {selected?<Review key={selected.id+'-'+selected.version} r={selected} advice={assess(selected,today)} name={name} viewer={viewer} send={submit} busy={busy}/>:<section>Chọn bộ lọc khác để xem hồ sơ.</section>}
    </div>
  </main>;
}

function Pointer({label,value}:{label:string;value:string}){
  return <p>{label} · {value.startsWith('https://')?<a href={value} target="_blank" rel="noreferrer">Mở nguồn ↗</a>:<code>{value}</code>}</p>;
}
const pattern='[A-Z][A-Z0-9]{1,14}(?:\\-[A-Z0-9]{1,15}){1,3}\\-20[0-9]{2}\\-[0-9]{4,8}';
function Review({r,name,viewer,send,busy,advice}:{advice:ReturnType<typeof assess>;r:ProgressItem;name:(id:string|null)=>string;viewer:string;send:(p:Record<string,unknown>)=>Promise<void>;busy:boolean}){
  const [mode,setMode]=useState<'progress'|'handoff'|'link'>(r.external?'link':'progress');
  const [code,setCode]=useState(''),[doc,setDoc]=useState(false),[noDate,setNoDate]=useState(false);
  const [tech,setTech]=useState(''),[business,setBusiness]=useState('');
  const h=r.handoff,finished=r.state==='done',current=h&&(h.techOK?h.business:h.technical);
  const canSign=h&&current===viewer&&r.reviewers.includes(viewer);
  const others=r.reviewers.filter(v=>v!==viewer);
  const priority=r.priority&&r.ownerCheck;
  const [vote,setVote]=useState<'accept'|'return'>(canSign?'accept':'return');
  const latest=r.history.find(item=>item.command.action==='progress')?.command;
  function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const data=new FormData(e.currentTarget),val=(s:string)=>String(data.get(s)??'').trim();
    if(h)return void send(vote==='accept'?{action:'accept',handoff:h.id,stage:h.techOK?'business':'technical'}:{action:'return',handoff:h.id,reason:val('returnReason')});
    if(mode==='link')return void send({action:'link',card:code});
    const common={action:mode,ownerConfirmed:true,internal:true};
    if(mode==='progress')return void send({...common,state:val('state'),next:val('next'),due:val('due')||null,reason:val('reason')||null,proof:val('proof')||null});
    void send({...common,technical:tech,business,mandate:val('mandate'),criteria:val('criteria'),techProof:val('techProof'),uatProof:val('uatProof'),
      artifact:{type:doc?'document':'code',sha:val('sha')}});
  }
  const options=(ids:string[])=>ids.map(id=><option key={id} value={id}>{name(id)}</option>);
  return <section>
    {advice.action&&<p className={css.info}><b>AI PM · {advice.recipient?name(advice.recipient):'BoM'}</b>{recommendations[advice.action]}</p>}

    <small>STT {r.stt} · {r.code} · v{r.version}</small>
    <h2>{r.title}</h2>
    <div className={css.info}><div>Người thực hiện<b>{name(r.assignee)}</b></div><div>Trạng thái<b>{stage(r)}</b></div>
      {!r.external&&<div>Hạn AI OS<b>{day(r.due)}</b></div>}</div>
    <p><a href={r.sourceUrl} target="_blank" rel="noreferrer">Xem đúng dòng gốc ↗</a> · Đối chiếu {time(r.observedAt)}</p>
    {!r.external&&<p>Bảng nguồn ghi <b>{r.reported}</b> · {day(r.sourceDue)}. Cần xác nhận riêng kết quả và phiên bản.</p>}
    {latest?.action==='progress'&&!r.ownerCheck&&!r.external&&<div className={css.success}>{summary(latest)}{latest.proof&&<Pointer label="Căn cứ" value={latest.proof}/>}</div>}
    {r.card?<div className={css.success}><h3>Việc do BU nghiệm thu</h3>
      <p>Chỉ ghi tiến độ và kết quả trên thẻ. Hạn hiện hành lấy tại LBROS.</p>
      <a href={cardUrl(r.card)} target="_blank" rel="noreferrer">Mở {r.card} ↗</a></div>:
      finished?<p className={advice.flags.has('done')?css.success:css.warn}>{advice.flags.has('done')?
        'Đã có xác nhận kỹ thuật và đầu ra cho cùng phiên bản.':'Chưa thấy đủ hai chữ ký BoM cho cùng hồ sơ. Cần đối chiếu biên nhận.'}</p>:
      r.state==='review'&&!h?<p>Việc đã trình theo quy trình trước. <a href="/">Xem hồ sơ gốc</a></p>:
      <form key={mode} onSubmit={submit}><fieldset disabled={busy}>
        {h?<><h3>Đối chiếu bản trình</h3><p>{h.artifact.type==='code'?'Git SHA':'SHA-256 tài liệu'} · <code>{h.artifact.sha}</code></p>
          <Pointer label="Ủy quyền theo việc" value={h.mandate}/><Pointer label="Tiêu chí" value={h.criteria}/>
          <Pointer label={'Kỹ thuật · '+name(h.technical)+(h.techOK?' · Đã đạt':'')} value={h.techProof}/>
          <Pointer label={'Thử đầu ra · '+name(h.business)} value={h.uatProof}/>
          <p>Đang chờ {name(current)} xác nhận {h.techOK?'đầu ra nội bộ':'kỹ thuật'}.</p>
          <label>Quyết định<select value={vote} onChange={e=>setVote(e.target.value as 'accept'|'return')}>
            {canSign&&<option value="accept">Đạt yêu cầu</option>}<option value="return">Trả lại hồ sơ</option></select></label>
          {vote==='return'&&<label>Lý do trả lại<select required name="returnReason" defaultValue=""><option value="">Chọn lý do</option>
            {(['scope','evidence','version','authority','assignment'] as const).map(k=><option value={k} key={k}>{reasons[k]}</option>)}</select></label>}
          <label className={css.tick}><input required type="checkbox" key={vote}/>Tôi đã đối chiếu đúng phiên bản và có thẩm quyền cho quyết định này.</label>
          <button className={css.primary}>{vote==='return'?'Trả lại và giữ lịch sử':h.techOK?'Xác nhận đầu ra và hoàn tất':'Xác nhận đạt kỹ thuật'}</button>
        </>:<>
          {r.ownerCheck&&!r.external&&<p className={css.warn}>{priority?'Người nhận và đầu mối BU cần xác nhận hiện trạng, vướng mắc và mốc tiếp theo. Chỉ một người dẫn nguồn kết luận tại đây. ':''}Tên đầu mối trên bảng khác người nhận hoặc còn trống. Nếu đổi người, dùng <a href="/bom">phiếu 3/3</a>.</p>}
          {!r.external&&<div className={css.filters}>
            <button type="button" aria-pressed={mode==='progress'} onClick={()=>setMode('progress')}>Xác nhận tiến độ</button>
            <button type="button" disabled={priority} aria-pressed={mode==='handoff'} onClick={()=>setMode('handoff')}>Trình nghiệm thu</button>
            {!r.receiptCount&&<button type="button" aria-pressed={mode==='link'} onClick={()=>setMode('link')}>BU nghiệm thu</button>}
          </div>}
          {mode==='link'?<><h3>Gắn thẻ có sẵn</h3><p>Tra thẻ trước khi gắn. Chỉ lưu mã tham chiếu. Hệ thống không tự kiểm được nội dung thẻ.</p>
            <label>Mã thẻ LBROS<input required value={code} onChange={e=>setCode(e.target.value.trim().toUpperCase())} maxLength={80} pattern={pattern} placeholder="IT-TECH-YYYY-NNNN"/></label>
            {new RegExp('^'+pattern+'$').test(code)&&<a href={cardUrl(code)} target="_blank" rel="noreferrer">Mở thẻ để đối chiếu ↗</a>}
            <label className={css.tick}><input type="checkbox" key={code} required/>Tôi đã mở thẻ, kiểm đúng việc, BU và người nhận.</label>
            <button className={css.primary}>Chỉ lưu mã thẻ LBROS</button>
          </>:<>
            <small>Dẫn nguồn bằng liên kết GitHub, Drive không có tham số hoặc sha256: kèm 64 ký tự hex. Không nhập nội dung tài liệu.</small>
            {mode==='progress'?<>
              <div className={css.pair}><label>Tiến độ<select required name="state" defaultValue={r.history.length?r.state:''}>
                <option value="">Chọn trạng thái</option>{r.state!=='doing'&&<option value="planned">Chưa triển khai</option>}
                <option value="doing">Đang làm</option><option value="blocked">Đang vướng</option></select></label>
                <label>Bước tiếp theo<select required name="next" defaultValue=""><option value="">Chọn bước</option>
                  {Object.entries(steps).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></div>
              <label className={css.tick}><input type="checkbox" checked={noDate} onChange={e=>setNoDate(e.target.checked)}/>Chưa chốt được mốc mới, giữ hạn cũ nếu có</label>
              {noDate?<label>Lý do<select required name="reason" defaultValue=""><option value="">Chọn lý do</option>
                {(['dependency','decision','scope','hold'] as const).map(k=><option value={k} key={k}>{reasons[k]}</option>)}</select></label>:
                <label>Mốc tiếp theo · giờ Việt Nam<input required type="date" name="due" defaultValue={r.due&&r.due>=new Date(Date.now()+25200000).toISOString().slice(0,10)?r.due:''}/></label>}
              <label>Căn cứ xác nhận {r.ownerCheck||r.priority?'(bắt buộc)':'(nếu có)'}<input name="proof" required={r.ownerCheck||r.priority} maxLength={500}/></label>
            </>:<>
              <h3>Ủy quyền cho hai người độc lập</h3>
              {others.length<2&&<p className={css.warn}>Cần hai ghế ngoài người trình và người tham gia thực hiện. Nếu người làm giữ ghế BoM, nhờ chính người đó trình hồ sơ.</p>}
              <div className={css.pair}><label>Kỹ thuật<select required value={tech} onChange={e=>setTech(e.target.value)}><option value="">Chọn người</option>{options(others.filter(id=>id!==business))}</select></label>
              <label>Đầu ra nội bộ<select required value={business} onChange={e=>setBusiness(e.target.value)}><option value="">Chọn người</option>{options(others.filter(id=>id!==tech))}</select></label></div>
              <label>Văn bản giao quyền đúng việc<input name="mandate" required/></label><label>Tiêu chí nghiệm thu<input name="criteria" required/></label>
              <label>Loại đầu ra<select onChange={e=>setDoc(e.target.value==='document')} value={doc?'document':'code'}><option value="code">Mã nguồn</option><option value="document">Tài liệu hoặc gói bằng chứng</option></select></label>
              <label>{doc?'SHA-256 · 64 ký tự':'Git SHA · 40 ký tự'}<input name="sha" key={String(doc)} required pattern={doc?'[a-f0-9]{64}':'[a-f0-9]{40}'}/></label>
              <label>Kết quả kiểm tra kỹ thuật<input required name="techProof"/></label><label>Kết quả thử đầu ra<input required name="uatProof"/></label>
            </>}
            <label className={css.tick}><input required type="checkbox"/>Đã xác minh người thực hiện là {name(r.assignee)}. Việc do Tech nghiệm thu nội bộ, không ghi tiến độ tại LBROS.</label>
            <button className={css.primary} disabled={!r.assignee||(mode==='handoff'&&others.length<2)}>{mode==='progress'?'Ghi xác nhận tiến độ':'Trình hai bước nghiệm thu'}</button>
          </>}
        </>}
      </fieldset></form>}
    <h3>Biên nhận · {r.receiptCount}</h3>
    {!r.history.length&&<p>Chưa có xác nhận trong đợt đối chiếu này.</p>}
    {r.history.map(a=><details key={a.id}><summary>{summary(a.command)} · {name(a.actor)} · {time(a.at)}</summary>
      <small>v{a.version} · {a.id}</small>
      {a.command.action==='progress'&&a.oldDue&&<p>Hạn trước · {time(a.oldDue)}</p>}
      {a.command.action==='progress'&&a.command.proof&&<Pointer label="Căn cứ" value={a.command.proof}/>}
      {a.command.action==='handoff'&&<><code>{a.command.artifact.sha}</code><Pointer label="Kỹ thuật" value={a.command.techProof}/><Pointer label="Đầu ra" value={a.command.uatProof}/></>}
    </details>)}
    {r.receiptCount>20&&<small>Hiển thị 20 biên nhận gần nhất.</small>}
  </section>;
}
