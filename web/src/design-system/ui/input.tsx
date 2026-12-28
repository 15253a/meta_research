import * as React from "react";
import { cn } from "@/design-system/lib/cn";

export type InputProps = React.InputHTMLAttributes<HTMLInputElement>;

export const Input = React.forwardRef<HTMLInputElement, InputProps>(
  ({ className, type = "text", ...props }, ref) => (
    <input
      ref={ref}
      type={type}
      className={cn(
        "flex h-9 w-full min-w-0 rounded-[10px] border border-mr-border bg-mr-surface-subtle/60 px-3 py-1",
        "text-[13px] leading-[1.45] text-mr-ink placeholder:text-mr-ink-muted",
        "transition-[border-color,background-color,box-shadow] duration-150",
        "hover:border-mr-border-strong focus-visible:bg-mr-surface focus-visible:border-mr-accent focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-mr-accent",
        "disabled:cursor-not-allowed disabled:bg-mr-surface-muted disabled:opacity-65",
        className,
      )}
      {...props}
    />
  ),
);
Input.displayName = "Input";
