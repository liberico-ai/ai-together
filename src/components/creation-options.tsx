'use client';
import {useEffect,useState} from 'react';
import type {CatalogProject} from '../server/work-requests';
import {api} from './api';

export type CreationOptions={
  projects:(CatalogProject & {direct:boolean;services:{id:string;name:string}[]})[];
  performers:{id:string;name:string}[];
};
export function useCreationOptions(){
  const [options,setOptions]=useState<CreationOptions>();
  const [error,setError]=useState('');
  useEffect(()=>{
    let live=true;
    api<CreationOptions>('/api/v1/work-requests/creation')
      .then(result=>{if(live)setOptions(result);})
      .catch(e=>{if(live)setError((e as Error).message);});
    return ()=>{live=false;};
  },[]);
  return {options,error};
}

export function ServiceChoice({project,optional=false}:{project?:CreationOptions['projects'][number];optional?:boolean}){
  if(!project?.direct) return null;
  return <label className="doc-field">Hệ thống<select key={project.id} required={!optional} name="serviceId">
    {project.services.length!==1&&<option value="">Chọn hệ thống</option>}
    {project.services.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}
  </select></label>;
}
