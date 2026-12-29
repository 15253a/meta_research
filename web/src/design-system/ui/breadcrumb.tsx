import * as React from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "@/design-system/lib/cn";

export function Breadcrumb({
  className,
  ...props
}: React.HTMLAttributes<HTMLElement>) {
  return (
    <nav
      aria-label="层级路径"
      className={cn("flex flex-wrap items-center gap-1 text-[12px] leading-[1.35]", className)}
      {...props}
    />
  );
}

export function BreadcrumbList({
  className,
  ...props
}: React.OlHTMLAttributes<HTMLOListElement>) {
  return (
    <ol
      className={cn("flex flex-wrap items-center gap-1 list-none m-0 p-0", className)}
      {...props}
    />
  );
}

export function BreadcrumbItem({
  className,
  ...props
}: React.LiHTMLAttributes<HTMLLIElement>) {
  return (
    <li className={cn("inline-flex items-center gap-1 min-w-0", className)} {...props} />
  );
}

export function BreadcrumbSeparator({ className }: { className?: string }) {
  return (
    <ChevronRight
      aria-hidden="true"
      className={cn("h-3.5 w-3.5 shrink-0 text-mr-ink-muted", className)}
    />
  );
}

export function BreadcrumbLink({
  className,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      className={cn(
        "rounded-[7px] px-2 py-0.5 text-[12px] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft",
        "transition-colors duration-150 cursor-pointer disabled:pointer-events-none disabled:opacity-55",
        className,
      )}
      {...props}
    />
  );
}

export function BreadcrumbPage({
  className,
  ...props
}: React.HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      aria-current="location"
      className={cn("px-1.5 py-0.5 text-[12px] font-semibold text-mr-ink", className)}
      {...props}
    />
  );
}
