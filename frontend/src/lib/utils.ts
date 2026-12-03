import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';
export function cn(...inputs: ClassValue[]) { return twMerge(clsx(inputs)); }
export function dateLabel(value?:string|null) { return value ? new Date(value).toLocaleDateString(undefined,{month:'short',day:'numeric'}) : 'No deadline'; }
export function dateInput(value?:string|null) { return value ? value.slice(0,10) : ''; }
export function initials(name:string) { return name.split(' ').map(x=>x[0]).slice(0,2).join('').toUpperCase(); }
export function download(content:string,filename:string,type='text/plain') { const url=URL.createObjectURL(new Blob([content],{type})); const anchor=document.createElement('a'); anchor.href=url;anchor.download=filename;anchor.click();URL.revokeObjectURL(url); }
export function toCSV(rows:Record<string,unknown>[]) { if(!rows.length)return '';const keys=Object.keys(rows[0]);const cell=(v:unknown)=>{let s=typeof v==='object'?JSON.stringify(v):String(v??'');if(/^[\s]*[=+@-]/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';};return [keys.map(cell).join(','),...rows.map(row=>keys.map(key=>cell(row[key])).join(','))].join('\n'); }
export function errorMessage(error:unknown) { return error instanceof Error?error.message:'Something went wrong. Please try again.'; }
