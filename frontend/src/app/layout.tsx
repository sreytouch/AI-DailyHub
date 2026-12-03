import type { Metadata } from 'next';
import type { ReactNode } from 'react';
import { Providers } from '@/components/providers';
import './globals.css';
export const metadata:Metadata={title:{default:'AI DailyHub — Your everyday AI assistant',template:'%s | AI DailyHub'},description:'One intelligent workspace for study, work, and everyday life.'};
export default function RootLayout({children}:{children:ReactNode}){return <html lang="en" suppressHydrationWarning><body><Providers>{children}</Providers></body></html>;}
