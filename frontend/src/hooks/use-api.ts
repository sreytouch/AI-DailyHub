'use client';
import { useMutation,useQuery,useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { api } from '@/services/api';
import { errorMessage } from '@/lib/utils';
export function useApi<T>(path:string,enabled=true,refetchInterval?:number|false){return useQuery<T>({queryKey:[path],queryFn:()=>api<T>(path),enabled,refetchInterval,retry:1});}
export function useAction<T,V>(fn:(variables:V)=>Promise<T>,message?:string){const client=useQueryClient();return useMutation({mutationFn:fn,onSuccess:()=>{void client.invalidateQueries();if(message)toast.success(message);},onError:error=>toast.error(errorMessage(error))});}
