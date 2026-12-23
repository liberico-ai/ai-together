'use client';
import {useState} from 'react';
import type {Commitment} from '../server/pm-commitments';
import {api} from './api';

type Ledger={rows:Commitment[];lead:boolean;enabled:boolean};
type Preview={preview:Commitment[];changes:number;unchanged:number;snapshot:string;links:number[];applied:boolean};
const labels={open:'Đang mở',closed:'Đã khép',cancelled:'Đã hủy'};
const path='/api/team/bom/commitments';

export function CommitmentPanel({project,today}:{project:string;today:string}){
  const [ledger,setLedger]=useState<Ledger>();
  const [batch,setBatch]=useState<{rows:Commitment[];preview:Preview}>();
  const [busy,setBusy]=useState(false),[agree,setAgree]=useState(false),[note,setNote]=useState('');
  const load=async()=>setLedger(await api<Ledger>(path+'?project='+encodeURIComponent(project)));
  async function run(fn:()=>Promise<void>){
    setNote('');setBusy(true);
    try{await fn();}catch(e){setNote(e instanceof Error?e.message:'Chưa đọc được sổ.');}
    finally{setBusy(false);}
  }
  async function preview(file:File){
    setBatch(undefined);setAgree(false);
    if(file.size>15000)throw Error('Tệp vượt 15 KB. Hãy chia nhỏ theo dự án.');
    let rows:Commitment[];
    try{rows=JSON.parse(await file.text());}catch{throw Error('Tệp JSON không hợp lệ.');}
    const result=await api<Preview>(path,{project,rows});
    setBatch({rows,preview:result});
  }
  async function apply(){
    if(!batch||!ledger?.enabled)return;
    const result=await api<Preview>(path,{project,rows:batch.rows,expected:batch.preview.snapshot,confirmLinks:agree});
    setBatch(undefined);setNote('Đã ghi '+result.changes+' thay đổi. Giữ nguyên '+result.unchanged+' mã.');
    await load();
  }
  const rows=batch?.preview.preview??ledger?.rows??[];
  return <details>
    <summary>Cam kết theo dõi</summary>
    <p>Tệp trích theo dự án. Không tải thư, bảng nguồn hay nội dung nghiệp vụ.</p>
    <p>Khép hoặc hủy chỉ dừng theo dõi. Bên giao nghiệm thu tại hệ thống của mình.</p>
    <button disabled={busy} onClick={()=>void run(async()=>{setBatch(undefined);await load();})}>Xem sổ</button>
    {ledger?.lead&&<label> Xem trước tệp JSON <input disabled={busy} type="file" accept=".json,application/json"
      onChange={e=>{const f=e.target.files?.[0];e.target.value='';if(f)void run(()=>preview(f));}}/></label>}
    {ledger?.lead&&!ledger.enabled&&<p>Chỉ xem trước. Tính năng ghi đang tắt.</p>}
    {ledger&&<p>{batch?'Bản xem trước':'Sổ hiện tại'} · {rows.length} mã</p>}
    {rows.length>0&&<div style={{overflowX:'auto'}}><table>
      <thead><tr><th>Nguồn · mã</th><th>Theo dõi</th><th>Người làm</th><th>Chờ phản hồi</th><th>Ngày hẹn</th><th>Số lần dời</th><th>Thay đổi</th><th>STT</th></tr></thead>
      <tbody>{rows.map(r=><tr key={r.source+'/'+r.code}>
        <td><a href={r.sourceUrl} target="_blank" rel="noreferrer">{r.source} · {r.code}</a></td>
        <td>{labels[r.status]}{r.closedOn&&' · '+r.closedOn} · v{r.version}</td>
        <td>{r.worker}</td><td>{r.status==='open'?<>{r.holder.side==='worker'?'Người làm':'Bên giao'} · {r.holder.name}</>:'—'}</td>
        <td>{r.due} {r.status==='open'&&(r.due<today?'· quá hẹn':r.due===today?'· hôm nay':'')}</td>
        <td>{r.moves??0}</td><td>{r.changedOn}</td><td>{r.stt??'Chưa nối'}</td>
      </tr>)}</tbody></table></div>}
    {batch&&<div><p>{batch.preview.changes} thay đổi · {batch.preview.unchanged} giữ nguyên</p>
      {batch.preview.links.length>0&&<label><input type="checkbox" checked={agree} onChange={e=>setAgree(e.target.checked)}/>
        Tôi đã kiểm các liên kết STT {batch.preview.links.join(', ')}</label>}
      <button disabled={busy||!ledger?.enabled||!batch.preview.changes||!!batch.preview.links.length&&!agree}
        onClick={()=>void run(apply)}>Xác nhận nhập cam kết</button></div>}
    {note&&<p role="status">{note}</p>}
  </details>;
}
