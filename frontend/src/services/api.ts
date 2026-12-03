export class ApiError extends Error { constructor(message:string,public status:number,public code?:string){super(message);this.name='ApiError';} }
export const API='/api/v1';
export async function api<T>(path:string,options:RequestInit={}):Promise<T> {
  const controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),90000);
  try {
    const headers=new Headers(options.headers); if(options.body && !(options.body instanceof FormData) && !(options.body instanceof URLSearchParams))headers.set('Content-Type','application/json');
    const response=await fetch(`${API}${path}`,{...options,headers,credentials:'include',signal:options.signal??controller.signal});
    if(!response.ok){let message=`Request failed (${response.status}).`;let code:string|undefined;try{const payload=await response.json();message=payload.error?.message||payload.detail?.message||(typeof payload.detail==='string'?payload.detail:message);code=payload.error?.code;}catch{}throw new ApiError(message,response.status,code);}
    if(response.status===204)return undefined as T;
    return await response.json() as T;
  } catch(error){if(error instanceof DOMException && error.name==='AbortError')throw new Error('The request took too long. Please try again.');throw error;}finally{clearTimeout(timeout);}
}
export const post=<T>(path:string,body:unknown={})=>api<T>(path,{method:'POST',body:JSON.stringify(body)});
export const patch=<T>(path:string,body:unknown)=>api<T>(path,{method:'PATCH',body:JSON.stringify(body)});
export const remove=(path:string)=>api<void>(path,{method:'DELETE'});
export const upload=<T>(path:string,file:File)=>{const data=new FormData();data.append('file',file);return api<T>(path,{method:'POST',body:data});};
export type StreamEvent={event:string;data:{text?:string;message?:string;message_id?:string}};
export function parseEvent(block:string):StreamEvent|null {let event='message';const lines:string[]=[];for(const line of block.split('\n')){if(line.startsWith('event:'))event=line.slice(6).trim();if(line.startsWith('data:'))lines.push(line.slice(5).trimStart());}if(!lines.length)return null;try{return {event,data:JSON.parse(lines.join('\n'))};}catch{return null;}}
export async function streamChat(id:string,body:{content:string;model?:string;retry_message_id?:string},signal:AbortSignal,onDelta:(text:string)=>void){
 const response=await fetch(`${API}/chat/conversations/${id}/messages`,{method:'POST',headers:{'Content-Type':'application/json'},credentials:'include',body:JSON.stringify(body),signal});
 if(!response.ok){const payload=await response.json().catch(()=>({}));throw new ApiError(payload.error?.message||'Could not send message.',response.status);}
 if(!response.body)throw new Error('Streaming is unavailable. Please retry.');
 const reader=response.body.getReader();const decoder=new TextDecoder();let buffer='';let completed=false;
 const consume=(block:string)=>{const item=parseEvent(block);if(!item)return;if(item.event==='delta'&&item.data.text)onDelta(item.data.text);if(item.event==='error')throw new Error(item.data.message||'Generation failed.');if(item.event==='done')completed=true;};
 try{while(true){const {done,value}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true}).replaceAll('\r\n','\n');let boundary;while((boundary=buffer.indexOf('\n\n'))>=0){consume(buffer.slice(0,boundary));buffer=buffer.slice(boundary+2);}}if(buffer.trim())consume(buffer);if(!completed&&!signal.aborted)throw new Error('The response stream ended early. You can retry the message.');}finally{reader.releaseLock();}
}
