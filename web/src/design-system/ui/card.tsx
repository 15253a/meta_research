import * as React from "react";
import { cn } from "@/design-system/lib/cn";

export type CardProps = React.HTMLAttributes<HTMLDivElement> & {
  surface?: "primary" | "subtle" | "muted";
  elevated?: boolean;
  interactive?: boolean;
};

export const Card = React.forwardRef<HTMLDivElement, CardProps>(
  ({ className, surface = "primary", elevated = false, interactive = false, ...props }, ref) => (
    <div
      ref={ref}
      className={cn(
        "rounded-[18px] border border-mr-border text-mr-ink min-w-0 transition-[border-color,box-shadow,background-color] duration-150 ease-out",
        surface === "primary" && "bg-mr-surface shadow-mr-card",
        surface === "subtle" && "bg-mr-surface-subtle",
        surface === "muted" && "bg-mr-surface-muted",
        elevated && "shadow-mr-elevated border-mr-border",
        interactive && "hover:border-mr-accent-border hover:shadow-mr-card-hover",
        className,
      )}
      {...props}
    />
  ),
);
Card.displayName = "Card";

export const CardHeader = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={cn(
      "flex flex-col gap-1 px-5 py-4 border-b border-mr-divider bg-mr-surface rounded-t-[18px]",
      className,
    )}
    {...props}
  />
));
CardHeader.displayName = "CardHeader";

export const CardTitle = React.forwardRef<
  HTMLHeadingElement,
  React.HTMLAttributes<HTMLHeadingElement>
>(({ className, ...props }, ref) => (
  <h3
    ref={ref}
    className={cn("text-[15px] leading-[1.4] font-semibold text-mr-ink", className)}
    {...props}
  />
));
CardTitle.displayName = "CardTitle";

export const CardDescription = React.forwardRef<
  HTMLParagraphElement,
  React.HTMLAttributes<HTMLParagraphElement>
>(({ className, ...props }, ref) => (
  <p
    ref={ref}
    className={cn("text-[13px] leading-[1.5] text-mr-ink-secondary", className)}
    {...props}
  />
));
CardDescription.displayName = "CardDescription";

export const CardContent = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div ref={ref} className={cn("px-5 py-4 min-w-0", className)} {...props} />
));
CardContent.displayName = "CardContent";

export const CardFooter = React.forwardRef<
  HTMLDivElement,
  React.HTMLAttributes<HTMLDivElement>
>(({ className, ...props }, ref) => (
  <div
    ref={ref}
    className={cn(
      "flex flex-wrap items-center justify-between gap-2 px-5 py-3 border-t border-mr-divider bg-mr-surface-subtle rounded-b-[18px]",
      className,
    )}
    {...props}
  />
));
CardFooter.displayName = "CardFooter";
