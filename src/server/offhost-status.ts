import policy from '../../deploy/offhost-policy.json';
// Pure projection shared by server and client. The clock is the original V4 UTC capture.
export type OffhostView={
  status:'disabled'|'unmeasured'|'ok'|'error';
  label:string;
  dumpAt:string|null;
  drillAt:string|null;
  expiresAt:number|null;
};

export function evaluateOffhost(input:unknown,now:number):OffhostView {
  const empty={dumpAt:null,drillAt:null,expiresAt:null};
  const bad={...empty,status:'error' as const,label:'Lỗi biên nhận'};
  if (input===undefined) return {...empty,status:'disabled',label:'Chưa bật'};
  if (!input || typeof input!=='object') return bad;
  const r=input as Record<string,unknown>;
  if (r.enabled===false) return {...empty,status:'disabled',label:'Chưa bật'};
  if (r.enabled!==true || r.invalid) return bad;
  if (r.shaMatch===false) return {...bad,label:'Bản sao hoặc SHA không khớp'};
  if (r.drillPass===false) return {...bad,label:'Diễn tập chưa đạt'};
  const waiting={...empty,status:'unmeasured' as const,label:'Chưa đo'};
  if (r.dumpAt===undefined && r.receivedAt===undefined && r.drillAt===undefined) return waiting;
  const valid=(value:unknown):value is string=>typeof value==='string' &&
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{3})?Z$/.test(value) && Date.parse(value)<=now+60000;
  if (!valid(r.dumpAt) || !valid(r.receivedAt) || r.shaMatch!==true ||
      Date.parse(r.receivedAt)<Date.parse(r.dumpAt)) return bad;
  const dumpAt=r.dumpAt, until=Date.parse(dumpAt)+26*3600000;
  const pending={...waiting,dumpAt,expiresAt:until,label:'Chờ xác nhận từ bên gửi'};
  if (r.drillAt===undefined && r.drillPass===undefined && r.senderConfirmed===false)
    return expireOffhost(pending,now);
  if (r.drillAt===undefined && r.drillPass===undefined)
    return expireOffhost({...waiting,dumpAt,expiresAt:until},now);
  if (!valid(r.drillAt) || r.drillPass!==true) return bad;
  // Pre-upgrade observations lack the final signal.
  if (r.senderConfirmed!==true) return expireOffhost(pending,now);
  return expireOffhost({dumpAt,drillAt:r.drillAt,status:'ok',label:'Đã nhận · Diễn tập '+policy.matchedTables+' bảng',
    expiresAt:Math.min(until,Date.parse(r.drillAt)+35*86400000)},now);
}

export function expireOffhost(value:OffhostView,now:number):OffhostView {
  return value.expiresAt!==null && now>value.expiresAt
    ? {...value,status:'error',label:'Quá hạn sao lưu hoặc diễn tập'}:value;
}

export function offhostAlerts(value?:OffhostView):string[] {
  return value && (value.status==='error'||value.status==='unmeasured')
    ? ['Bản sao ngoài máy · '+value.label] : [];
}
