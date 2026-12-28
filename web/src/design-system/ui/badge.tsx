import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/design-system/lib/cn";

export const badgeVariants = cva(
  [
    "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5",
    "text-[12px] leading-[1.35] font-medium whitespace-nowrap select-none",
    "transition-colors duration-150",
  ].join(" "),
  {
    variants: {
      tone: {
        neutral:
          "bg-mr-surface-muted border-mr-border/70 text-mr-ink-secondary hover:bg-mr-surface-hover hover:text-mr-ink",
        accent:
          "bg-mr-accent-soft border-mr-accent-border/80 text-mr-accent-fg-soft hover:bg-mr-accent-soft-hover hover:text-mr-accent-fg-soft-hover",
        committed:
          "bg-mr-committed-bg border-mr-committed-border/80 text-mr-committed-fg hover:bg-mr-committed-bg-hover hover:text-mr-committed-fg-hover",
        running:
          "bg-mr-running-bg border-mr-running-border/80 text-mr-running-fg hover:bg-mr-running-bg-hover hover:text-mr-running-fg-hover",
        pending:
          "bg-mr-pending-bg border-mr-pending-border/80 text-mr-pending-fg hover:bg-mr-pending-bg-hover hover:text-mr-pending-fg-hover",
        barrier:
          "bg-mr-barrier-bg border-mr-barrier-border/80 text-mr-barrier-fg hover:bg-mr-barrier-bg-hover hover:text-mr-barrier-fg-hover",
        blocker:
          "bg-mr-blocker-bg border-mr-blocker-border/85 text-mr-blocker-fg hover:bg-mr-blocker-bg-hover hover:text-mr-blocker-fg-hover",
        cancelled:
          "bg-mr-cancelled-bg border-mr-cancelled-border/80 text-mr-cancelled-fg hover:bg-mr-cancelled-bg-hover hover:text-mr-cancelled-fg-hover",
        escalation:
          "bg-mr-escalation-bg border-mr-escalation-border/80 text-mr-escalation-fg hover:bg-mr-escalation-bg-hover hover:text-mr-escalation-fg-hover",
        caution:
          "bg-mr-caution-bg border-mr-caution-border/85 text-mr-caution-fg hover:bg-mr-caution-bg-hover hover:text-mr-caution-fg-hover",
        idea: "bg-mr-stage-idea-soft border-mr-stage-idea-border text-mr-stage-idea",
        plan: "bg-mr-stage-plan-soft border-mr-stage-plan-border text-mr-stage-plan",
        bundle: "bg-mr-stage-bundle-soft border-mr-stage-bundle-border text-mr-stage-bundle",
        reasoning:
          "bg-mr-stage-reasoning-soft border-mr-stage-reasoning-border text-mr-stage-reasoning",
      },
    },
    defaultVariants: {
      tone: "neutral",
    },
  },
);

export type BadgeTone = NonNullable<VariantProps<typeof badgeVariants>["tone"]>;

export type BadgeProps = React.HTMLAttributes<HTMLSpanElement> &
  VariantProps<typeof badgeVariants> & {
    dot?: boolean;
    pulse?: boolean;
  };

export function Badge({
  className,
  tone,
  dot = false,
  pulse = false,
  children,
  ...props
}: BadgeProps) {
  return (
    <span className={cn(badgeVariants({ tone }), className)} {...props}>
      {dot ? (
        <span
          aria-hidden="true"
          data-motion-active={pulse ? "true" : "false"}
          className={cn(
            "mr-pulse-dot inline-block h-1.5 w-1.5 shrink-0 rounded-full",
            tone === "running" ? "bg-[#159987]" : "bg-current",
          )}
        />
      ) : null}
      {children}
    </span>
  );
}
