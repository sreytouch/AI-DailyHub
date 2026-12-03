import { FileText } from 'lucide-react';
import type { Citation } from '@/types';

type SourcesProps =
  | { citations: Citation[]; items?: never }
  | { items: Citation[]; citations?: never };

export function Sources(props: SourcesProps) {
  const citations = props.citations ?? props.items;
  return citations.length ? <div className="mt-5 space-y-2 border-t border-border pt-4"><p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Source passages</p>{citations.map((source,i)=><details key={`${source.chunk_id}-${i}`} className="rounded-lg border border-border p-3 text-xs"><summary className="cursor-pointer font-medium"><FileText className="mr-2 inline h-3.5 w-3.5"/>{source.filename} · {source.location}</summary><blockquote className="mt-3 whitespace-pre-wrap border-l-2 border-blue-300 pl-3 leading-6 text-muted-foreground">{source.excerpt}</blockquote></details>)}</div> : null;
}
