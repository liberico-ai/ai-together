import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {z} from 'zod';
import type {Queryable} from './db';
import type {Work} from './types';
import {AppError,invariant} from './errors';

const hash=z.string().regex(/^[0-9a-f]{64}$/);
export const cardCode=z.string().trim().toUpperCase().regex(/^[A-Z][A-Z0-9]{1,14}(?:-[A-Z0-9]{1,15}){1,3}-20\d\d-\d{4,8}$/);
const entry=z.object({
  stt:z.number().int().positive(), code:z.string().regex(/^[A-Z0-9-]{3,40}$/),
  titleHash:hash, bu:z.enum(['LBRC','XECA','IBS HI']),
  reported:z.enum(['Hoàn thành','Chưa triển khai','Đang triển khai']),
  sourceDue:z.iso.date().nullable(), priority:z.boolean(), checkOwner:z.boolean(),
  route:z.enum(['classify','internal','lbros']),card:cardCode.nullable()
}).strict().refine(x=>!x.card||x.route==='lbros');
export const planSchema=z.object({
  sourceId:z.string().regex(/^[a-zA-Z0-9_-]{10,180}$/),sheet:z.literal('Đầu việc Tech'),
  gid:z.string().regex(/^\d{1,18}$/),observedAt:z.iso.datetime(),rows:z.array(entry).min(1).max(200)
}).strict().refine(({rows})=>['code','stt','card'].every(k=>{
  const keys=rows.map(r=>r[k as keyof typeof r]).filter(Boolean);return new Set(keys).size===keys.length;
}));
export type ReviewPlan=z.infer<typeof planSchema>;
export type PlanEntry=ReviewPlan['rows'][number];
export const digest=(v:string)=>createHash('sha256').update(v).digest('hex');
export const sheetRef=(plan:ReviewPlan,e:PlanEntry)=>plan.sourceId+'/'+plan.sheet+'!A'+(e.stt+1)+':H'+(e.stt+1);

// Deployment-private, pinned read-only snapshot. Never bundle team identifiers in the client or a public repo.
export async function readPlan(tenant:string):Promise<ReviewPlan|null> {
  const file=process.env.LIBETECH_BOM_PLAN_FILE, expected=process.env.LIBETECH_BOM_PLAN_SHA256;
  if(!file&&!expected)return null;
  if(!process.env.LIBETECH_TENANT_ID)throw new AppError('PLAN_INVALID','Thiếu phạm vi triển khai.',503);
  if(tenant!==process.env.LIBETECH_TENANT_ID)return null;
  try{
    if(!file||!expected||!file.startsWith('/'))throw Error();
    const text=await readFile(file,'utf8');
    if(text.length>200000||digest(text)!==expected)throw Error();
    return planSchema.parse(JSON.parse(text));
  }catch{throw new AppError('PLAN_INVALID','Chưa xác minh được danh sách đối chiếu. Liên hệ vận hành.',503);}
}

// A seat can see the import row, an ordinary performer cannot. Match the immutable creation reference
// so even the original work editor cannot write a second state for a BU card.
export async function reviewRoute(w:Work,events:{kind:string;payload:Record<string,unknown>}[]){
  const created=events.find(e=>e.kind==='created'&&e.payload.origin==='import');
  const plan=created?await readPlan(w.tenant_id):null;
  const row=plan?.rows.find(r=>sheetRef(plan,r)===created?.payload.sourceRef);
  const link=events.find(e=>e.kind==='bom_lbros_link')?.payload.card;
  const card=link?cardCode.parse(link):row?.card;
  if(card||row?.route==='lbros')return {kind:'lbros' as const,card:card??null};
  if(events.some(e=>e.kind==='bom_handoff'&&e.payload.revision===w.revision))return {kind:'review' as const,card:null};
  return null;
}
export async function guardOriginalEditor(tx:Queryable,w:Work){
  const events=(await tx.query<{kind:string;payload:Record<string,unknown>}>(`SELECT kind,payload FROM audit_events
    WHERE work_id=$1 AND kind IN ('created','bom_lbros_link','bom_handoff')`,[w.id])).rows;
  const route=await reviewRoute(w,events);
  invariant(route?.kind!=='lbros','LBROS_ONLY','Việc này do BU xác nhận. Mở thẻ từ trang Tiến độ BoM.',409);
  invariant(route?.kind!=='review','BOM_REVIEW_REQUIRED','Hồ sơ đã trình BoM. Dùng trang Tiến độ BoM để quyết định hoặc trả lại.',409);
}
