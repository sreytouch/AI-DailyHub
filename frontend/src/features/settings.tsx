'use client';

import { LogOut, Moon, ShieldCheck, Sun, Trash2 } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { toast } from 'sonner';
import { useAction, useApi } from '@/hooks/use-api';
import { api, patch, remove } from '@/services/api';
import { usePreferences } from '@/stores/preferences';
import type { Config, Memory, Page, Usage, User } from '@/types';
import { Badge, Button, Card, Empty, ErrorState, Input, Loading, PageTitle } from '@/components/ui';

export function Settings() {
  const router = useRouter();
  const me = useApi<User>('/users/me');
  const config = useApi<Config>('/config');
  const usage = useApi<Usage>('/usage');
  const memories = useApi<Page<Memory>>('/memories?limit=100');
  const { theme, toggleTheme } = usePreferences();
  const [name, setName] = useState<string>();
  const updateAccount = useAction(
    () => patch<User>('/users/me', { name: (name ?? me.data?.name ?? '').trim() }),
    'Account updated',
  );
  const deleteMemory = useAction((id: string) => remove(`/memories/${id}`), 'Memory removed');

  async function logout() {
    try {
      await api<void>('/auth/logout', { method: 'POST' });
      router.replace('/login');
      router.refresh();
    } catch {
      toast.error('Could not sign out. Please try again.');
    }
  }

  if (me.isPending) return <Loading />;
  if (me.error || !me.data) return <ErrorState error={me.error ?? new Error('Account unavailable.')} retry={() => void me.refetch()} />;

  const aiTone = config.data?.ai_mode === 'openai' ? 'green' : config.data?.ai_mode === 'mock' ? 'amber' : 'neutral';

  return <>
    <PageTitle eyebrow="Your workspace, your way" title="Settings" description="Manage your account, appearance, AI usage, and the memories you have explicitly saved." />
    <div className="grid items-start gap-6 xl:grid-cols-2">
      <Card>
        <h2 className="font-semibold">Account</h2>
        <p className="mt-2 text-sm text-muted-foreground">Signed in as {me.data.email}</p>
        <form className="mt-5 space-y-4" onSubmit={async event => { event.preventDefault(); await updateAccount.mutateAsync(); }}>
          <label className="block text-sm font-medium">Display name
            <Input className="mt-2" maxLength={120} value={name ?? me.data.name ?? ''} onChange={event => setName(event.target.value)} />
          </label>
          <div className="flex flex-wrap gap-3">
            <Button disabled={updateAccount.isPending}>{updateAccount.isPending ? 'Saving…' : 'Save account'}</Button>
            <Button type="button" variant="outline" onClick={logout}><LogOut className="h-4 w-4" />Sign out</Button>
          </div>
        </form>
      </Card>

      <Card>
        <h2 className="font-semibold">Appearance</h2>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">Choose the theme used on this device.</p>
        <Button className="mt-5" variant="outline" onClick={toggleTheme}>
          {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          Switch to {theme === 'dark' ? 'light' : 'dark'} mode
        </Button>
      </Card>

      <Card>
        <div className="flex items-center justify-between gap-3">
          <div><h2 className="font-semibold">AI usage</h2><p className="mt-2 text-sm text-muted-foreground">Daily limits protect predictable usage.</p></div>
          {config.data && <Badge tone={aiTone}>{config.data.ai_mode} mode</Badge>}
        </div>
        {usage.isPending ? <Loading /> : usage.error ? <ErrorState error={usage.error} retry={() => void usage.refetch()} /> : usage.data && <div className="mt-5 grid grid-cols-2 gap-4 text-sm">
          <div className="rounded-xl bg-secondary p-4"><p className="text-muted-foreground">Tokens today</p><p className="mt-2 text-xl font-semibold">{usage.data.tokens_used.toLocaleString()} / {usage.data.token_limit.toLocaleString()}</p></div>
          <div className="rounded-xl bg-secondary p-4"><p className="text-muted-foreground">Estimated cost</p><p className="mt-2 text-xl font-semibold">${usage.data.estimated_cost_usd.toFixed(4)} / ${usage.data.budget_usd.toFixed(2)}</p></div>
        </div>}
      </Card>

      <Card>
        <div className="flex items-start gap-3"><ShieldCheck className="mt-0.5 h-5 w-5 text-emerald-500" /><div><h2 className="font-semibold">Saved AI memories</h2><p className="mt-2 text-sm leading-6 text-muted-foreground">Only information you approved appears here. Remove anything you no longer want used as context.</p></div></div>
        {memories.isPending ? <Loading /> : memories.error ? <ErrorState error={memories.error} retry={() => void memories.refetch()} /> : memories.data?.items.length ? <div className="mt-5 divide-y divide-border">{memories.data.items.map(memory => <div key={memory.id} className="flex items-start gap-3 py-4"><div className="min-w-0 flex-1"><Badge>{memory.category}</Badge><p className="mt-2 text-sm leading-6">{memory.content}</p></div><Button variant="ghost" size="icon" aria-label="Delete memory" disabled={deleteMemory.isPending} onClick={() => deleteMemory.mutate(memory.id)}><Trash2 className="h-4 w-4" /></Button></div>)}</div> : <Empty title="No saved memories" description="Memories you explicitly approve in AI Chat will appear here." />}
      </Card>
    </div>
  </>;
}
