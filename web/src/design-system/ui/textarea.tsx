import * as React from "react";
import { cn } from "@/design-system/lib/cn";

export type TextareaProps = React.TextareaHTMLAttributes<HTMLTextAreaElement>;

export const Textarea = React.forwardRef<HTMLTextAreaElement, TextareaProps>(
  ({ className, ...props }, ref) => (
    <textarea
      ref={ref}
      className={cn(
        "flex min-h-[78px] w-full min-w-0 rounded-[10px] border border-mr-border bg-mr-surface-subtle/60 px-3.5 py-2.5",
        "text-[13px] leading-[1.55] text-mr-ink placeholder:text-mr-ink-muted",
        "transition-[border-color,background-color,box-shadow] duration-150 resize-y",
        "hover:border-mr-border-strong focus-visible:bg-mr-surface focus-visible:border-mr-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-mr-accent",
        "disabled:cursor-not-allowed disabled:bg-mr-surface-muted disabled:opacity-65",
        className,
      )}
      {...props}
    />
  ),
);
Textarea.displayName = "Textarea";
