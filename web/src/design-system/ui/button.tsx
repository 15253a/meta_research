import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { Loader2 } from "lucide-react";
import { cn } from "@/design-system/lib/cn";

export const buttonVariants = cva(
  [
    "inline-flex items-center justify-center gap-1.5 whitespace-nowrap font-medium",
    "rounded-[10px] transition-[background-color,border-color,color,box-shadow,transform] duration-150 ease-out cursor-pointer select-none",
    "active:scale-[0.985] disabled:pointer-events-none disabled:opacity-55",
    "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
  ].join(" "),
  {
    variants: {
      variant: {
        primary:
          "bg-mr-navy text-white border border-transparent shadow-[0_6px_18px_rgba(23,32,51,0.14)] hover:bg-mr-navy-hover",
        brand:
          "bg-mr-accent text-white border border-transparent shadow-[0_6px_18px_rgba(83,73,214,0.2)] hover:bg-mr-accent-hover",
        secondary:
          "bg-mr-surface-muted text-mr-ink border border-transparent hover:bg-mr-surface-hover",
        outline:
          "bg-mr-surface text-mr-ink border border-mr-border hover:bg-mr-accent-soft/55 hover:border-mr-accent-border hover:text-mr-accent-fg-soft-hover",
        ghost:
          "bg-transparent text-mr-ink-secondary border border-transparent hover:bg-mr-accent-soft/75 hover:text-mr-accent-fg-soft",
        caution:
          "bg-[#9A4E07] text-white border border-transparent shadow-[0_6px_16px_rgba(154,78,7,0.18)] hover:bg-[#7D3E05]",
        danger:
          "bg-[#9E2F2B] text-white border border-transparent shadow-[0_6px_16px_rgba(158,47,43,0.18)] hover:bg-[#80221F]",
      },
      size: {
        sm: "h-8 px-3 text-[12px] leading-[1.35]",
        md: "h-9 px-3.5 text-[13px] leading-[1.45]",
        lg: "h-10 px-4 text-[13px] leading-[1.45]",
        icon: "h-9 w-9 p-0 text-[13px]",
      },
    },
    defaultVariants: {
      variant: "outline",
      size: "md",
    },
  },
);

export type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean;
    loading?: boolean;
    loadingText?: string;
  };

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    {
      className,
      variant,
      size,
      asChild = false,
      loading = false,
      loadingText,
      disabled,
      children,
      type = "button",
      ...props
    },
    ref,
  ) => {
    if (asChild) {
      return (
        <Slot
          ref={ref}
          className={cn(buttonVariants({ variant, size }), className)}
          aria-busy={loading || undefined}
          {...props}
        >
          {children}
        </Slot>
      );
    }

    return (
      <button
        ref={ref}
        type={type}
        disabled={disabled || loading}
        aria-busy={loading || undefined}
        className={cn(buttonVariants({ variant, size }), className)}
        {...props}
      >
        {loading ? (
          <>
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin mr-spin" aria-hidden="true" />
            <span>{loadingText ?? children}</span>
          </>
        ) : (
          children
        )}
      </button>
    );
  },
);
Button.displayName = "Button";
