export type Role = 'manager' | 'engineer' | 'technical' | 'business' | 'viewer' | 'bot';
export type ReportPermission = 'people_read' | 'quality_review' | 'report_approve';
export type DocApprovalPermission = `doc_approve:${DocType}`;
export type GrantPermission = ReportPermission | DocApprovalPermission;
export type ProjectGrant = { projectId:string; role:Exclude<Role,'bot'>; reportPermissions:GrantPermission[] };
export type Principal = { id: string; tenantId: string; projectIds: string[]; name: string; role: Role; grants?:ProjectGrant[]; accountAdmin?:boolean; accountOperator?:boolean; techMember?:boolean; techBom?:boolean };
export function projectRole(p:Principal,projectId:string):Role {
  if(p.role==='bot') return 'bot';
  if(!p.projectIds.includes(projectId)) return 'viewer';
  return p.grants ? p.grants.find(g=>g.projectId===projectId)?.role ?? 'viewer' : p.role;
}
export type Project = { id: string; name: string; bu: string };
export type Service = { id: string; project_id: string; name: string; owner: string; repository: string; environment: string; observed_sha: string | null; observed_at: string | null; desired_sha: string | null };
export type State = 'planned' | 'doing' | 'review' | 'blocked' | 'done';
export type Work = { id: string; tenant_id: string; project_id: string; service_id: string; code: string; title: string; state: State; priority: 'high' | 'normal'; assignee_id: string | null; technical_id: string | null; business_id: string | null; due_at: string | null; criteria: string; spec_url: string | null; source_sha: string | null; version: number; revision: number; created_at: string; updated_at: string };
export type Evidence = { id: string; work_id: string; kind: string; source_id: string; source_type: string; source_sha: string; revision: number; ingested_at: string; quality_score: number; note: string; actor_id: string };
export type AuditEvent = { id: string; work_id: string; actor_id: string; kind: string; payload: Record<string, unknown>; created_at: string };
export type Acceptance = { technical: boolean; business: boolean };
export type WorkDetail = { reviewRoute?:{kind:'lbros'|'review';card:string|null}; work: Work; evidence: Evidence[]; events: AuditEvent[]; acceptance: Acceptance };
export type Summary = { total: number; doing: number; review: number; done: number; blocked: number; missing_owner: number; missing_due: number; overdue: number; missing_spec: number };
export type Overview = { summary: Summary; asOf: string | null; source: 'Z2'; synthetic: boolean };
export type Reconciliation = {code:string;source_sha:string;source_id:string;source_type:string;ingested_at:string;quality_score:string;result:Record<string,unknown>};
export type WorkspaceData = { people:Principal[]; reconciliations:Reconciliation[]; projects: Project[]; services: Service[]; work: Work[]; overview: Overview };
export type ProjectProfile = { project_id: string; objective: string; owner_bu: string; pm_label: string; vault_pointer: string | null; repo_url: string | null; status: 'proposed' | 'active' | 'paused' | 'closed'; version: number; updated_at: string };
export type ProjectChannel = { id: string; project_id: string; chat_id: string; topic_id: string; mode: 'command_reply' | 'active'; state: 'proposed' | 'active' | 'disabled'; policy_version: string; enabled_from: string | null; approver_id: string | null; created_at: string };
export type ProjectRegistry = { project: Project; profile: ProjectProfile | null; channels: ProjectChannel[]; domain: { code: 'LIBERICO_BU' | 'XECA' | 'IBS_HI' | null; label: string; countsTowardTotals: boolean } };
export type DocType='project_index'|'change_brief'|'requirements'|'design'|'plan'|'verification'|'guide'|'other';
export type SourceType='drive'|'git'|'vault';
export type SourceState='fresh'|'stale'|'unavailable'|'denied'|'not-configured'|'partially-received';
export type SourceLink={kind:'z2_source_ref';value:string;label:'chưa đối soát';present?:boolean};
export type SourceRef={kind:'git_sha'|'url'|'z2_source_ref';label:string;value:string};
export type DocumentMetadata={author?:string;reviewer?:string;authorityNote?:string;audienceNote?:string;readingLimits?:string;missingFields:string[]};
export type DocumentRecord={id:string;project_id:string;ref_code:string;doc_type:DocType;title:string;source_type:SourceType;canonical_uri:string;owner_label:string;classification:'unclassified';metadata:DocumentMetadata;source_links:SourceLink[];source_state:SourceState;source_checked_at:string|null;review_due_at:string|null;freeze_state:'SOURCE_NOT_FROZEN';latest_revision_id:string|null;approved_revision_id:string|null;version:number;created_at:string;updated_at:string};
export type DocumentRevision={id:string;document_id:string;revision_no:number;based_on_revision_id:string|null;source_revision:string|null;source_hash:string|null;hash_verification:'self_declared';source_modified_at:string|null;snapshot_ref:null;changes:{summary:string;present:string[];missing:string[]};source_refs:SourceRef[];proposed_by:string;created_at:string};
export type RegistryEvent={id:string;entity_type:string;entity_id:string;actor_id:string;kind:string;payload:Record<string,unknown>;created_at:string};
export type DocumentDetail={record:DocumentRecord;revisions:DocumentRevision[];events:RegistryEvent[]};
export type DocumentIndexRow={document_id:string;project_id:string;ref_code:string;doc_type:DocType;title:string;owner_label:string;source_type:SourceType;latest_revision_no:number|null;approved_revision_no:number|null;hash_verification:'self_declared'|'verified'|null;source_state:SourceState;freeze_state:'SOURCE_NOT_FROZEN';missing_count:number;review_due_at:string|null;record_updated_at:string;projected_at:string;z1_version:number|null;stale:boolean};
export type AttachmentState='stored'|'failed'|'too_large'|'unsupported_type';
export type IntakeAttachmentInput=
  |{state:'stored';locator:string;sha256:string;mimeType:string;sizeBytes:number;fileName?:string}
  |{state:'failed';reasonCode:string;mimeType?:string;sizeBytes?:number;fileName?:string};
export type IntakeEventInput={context:{telegramId:string;chatId:string;chatType:'group'|'supergroup';profile:'libetech';messageId:string;topicId?:string;replyToMessageId?:string;mediaGroupId?:string};
  observedAt:string;editedAt?:string;addressed:boolean;spooled:boolean;forwarded:boolean;actorLabel?:string;
  text:string;textTruncated:boolean;contentHash:string;traceId:string;attachment?:IntakeAttachmentInput};
export type IntakeAck={sourceEventId:string;revisionNo:number;candidateRef:string|null;replayed:boolean;persisted:true;receipt:'queued'|'withheld'|'none';reason?:string};
