'use client';
import { QueryClient,QueryClientProvider } from '@tanstack/react-query';
import { useEffect,useState,type ReactNode } from 'react';
import { Toaster } from 'sonner';
import { usePreferences } from '@/stores/preferences';
export function Providers({children}:{children:ReactNode}){const[client]=useState(()=>new QueryClient({defaultOptions:{queries:{staleTime:20000,refetchOnWindowFocus:false}}}));const theme=usePreferences(s=>s.theme);useEffect(()=>{document.documentElement.classList.toggle('dark',theme==='dark');},[theme]);return <QueryClientProvider client={client}>{children}<Toaster richColors closeButton position="bottom-right" theme={theme}/></QueryClientProvider>;}
