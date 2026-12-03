'use client';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';
export function Markdown({content}:{content:string}){return <div className="markdown"><ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]} skipHtml components={{a:props=><a {...props} target="_blank" rel="noopener noreferrer"/>,img:()=>null}}>{content}</ReactMarkdown></div>;}
