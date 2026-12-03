'use client';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
type Preferences={theme:'light'|'dark';sidebarOpen:boolean;toggleTheme:()=>void;setSidebarOpen:(value:boolean)=>void};
export const usePreferences=create<Preferences>()(persist((set)=>({theme:'light',sidebarOpen:false,toggleTheme:()=>set(state=>({theme:state.theme==='light'?'dark':'light'})),setSidebarOpen:sidebarOpen=>set({sidebarOpen})}),{name:'dailyhub-preferences',partialize:state=>({theme:state.theme})}));
