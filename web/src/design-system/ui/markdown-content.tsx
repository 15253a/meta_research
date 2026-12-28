import * as React from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { cn } from "@/design-system/lib/cn";

function safeUrlTransform(url: string): string {
  const trimmed = url.trim();
  if (/^(https?:|mailto:|\/|#)/i.test(trimmed)) {
    return trimmed;
  }
  return "";
}

const markdownComponents: Components = {
  a: ({ href, children, ...props }) => {
    const isExternal = typeof href === "string" && /^https?:\/\//i.test(href);
    return (
      <a
        href={href}
        target={isExternal ? "_blank" : undefined}
        rel={isExternal ? "noopener noreferrer" : undefined}
        {...props}
      >
        {children}
      </a>
    );
  },
  table: ({ children, ...props }) => (
    <div className="mr-md-table-wrap">
      <table {...props}>{children}</table>
    </div>
  ),
  input: ({ type, checked, ...props }) =>
    type === "checkbox" ? (
      <input
        type="checkbox"
        checked={Boolean(checked)}
        readOnly
        disabled
        aria-label={checked ? "已完成事项" : "待处理事项"}
        {...props}
      />
    ) : (
      <input type={type} {...props} />
    ),
};

export type MarkdownContentProps = {
  content: string;
  className?: string;
};

/** Safe GFM Markdown renderer for Companion messages and scientific notes (raw HTML disabled). */
export function MarkdownContent({ content, className }: MarkdownContentProps) {
  return (
    <div className={cn("mr-markdown", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        urlTransform={safeUrlTransform}
        components={markdownComponents}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
