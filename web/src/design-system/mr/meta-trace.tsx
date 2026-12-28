import * as React from "react";
import { cn } from "@/design-system/lib/cn";

export type MetaTraceVariant =
  | "signature"
  | "active"
  | "milestone"
  | "assistant"
  | "entry";

export type MetaTraceProps = {
  variant?: MetaTraceVariant;
  /** Enables restrained breathing pulse (strictly disabled by prefers-reduced-motion & still-picture mode). */
  active?: boolean;
  /** Upward-arching curvature for live advancing states. */
  working?: boolean;
  className?: string;
};

const ARTWORK: Record<
  MetaTraceVariant,
  {
    viewBox: string;
    sizeClass: string;
    path: (working: boolean) => string;
    x: number;
    y: number;
    radius: number;
  }
> = {
  signature: {
    viewBox: "0 0 40 40",
    sizeClass: "h-7 w-7",
    path: () =>
      "M5 33 C9 26 15.5 21.5 21 19 C26.5 16.5 32 12 35 7.5 L35.6 9.1 C32.4 13.9 27 18.4 21.3 20.9 C15.8 23.3 10.2 27.6 8.8 34.4 Z",
    x: 35,
    y: 8,
    radius: 2.8,
  },
  active: {
    viewBox: "0 0 24 24",
    sizeClass: "h-5 w-5",
    path: (working) =>
      working
        ? "M3 17.5 C6 12.2 11 9.2 17.5 7 L17.8 8.2 C11.6 10.4 6.8 13.4 5 18.4 Z"
        : "M3 17.5 C9 16.2 14 12.2 17.5 7 L18.4 8 C15 13.2 10 17.8 4 19 Z",
    x: 18,
    y: 7.2,
    radius: 2.3,
  },
  milestone: {
    viewBox: "0 0 18 18",
    sizeClass: "h-4 w-4",
    path: () =>
      "M2.5 13.5 C4.5 9.8 8 7.5 12.5 5.6 L12.8 6.6 C8.6 8.5 5.3 10.8 4.1 14.2 Z",
    x: 13.2,
    y: 5.5,
    radius: 2.1,
  },
  assistant: {
    viewBox: "0 0 32 32",
    sizeClass: "h-7 w-7",
    path: () =>
      "M7.5 23.5 C9.5 19.5 12.5 16.8 16 15 C19.2 13.3 22.5 10.2 24.4 7.8 L24.8 8.9 C22.8 11.4 19.6 14.5 16.4 16.2 C13 18 10.2 20.6 9.3 24.4 Z",
    x: 24.5,
    y: 8,
    radius: 2.3,
  },
  entry: {
    viewBox: "0 0 20 20",
    sizeClass: "h-4 w-4",
    path: (working) =>
      working
        ? "M3 14.5 C5.4 10.2 9.4 7.8 14.6 6 L14.9 7 C10 8.8 6.2 11.2 4.6 15.2 Z"
        : "M3 14.5 C7.5 13.6 11.8 10.4 14.6 6 L15.4 6.8 C12.4 11.2 8.2 14.8 3.8 15.6 Z",
    x: 15,
    y: 6.2,
    radius: 1.9,
  },
};

/**
 * Upgraded Lumen MetaTrace arc-and-star identity.
 * Use with restraint: brand header, spectrum/active pulse, milestone discoveries, and Companion orb.
 */
export function MetaTrace({
  variant = "signature",
  active = false,
  working = false,
  className,
}: MetaTraceProps) {
  const art = ARTWORK[variant];
  const allowMotion = active && variant !== "assistant" && variant !== "signature";
  const pathFill =
    variant === "signature"
      ? "#3B4B6B"
      : variant === "assistant"
        ? "#4F46C5"
        : variant === "milestone"
          ? "#8E4D20"
          : "currentColor";
  const dotFill =
    variant === "signature" || variant === "assistant"
      ? "#5349D6"
      : variant === "milestone"
        ? "#5349D6"
        : "currentColor";

  return (
    <span
      aria-hidden="true"
      data-mr-trace={variant}
      data-motion-active={allowMotion ? "true" : "false"}
      className={cn(
        "mr-trace-glyph inline-flex shrink-0 items-center justify-center leading-none select-none",
        art.sizeClass,
        className,
      )}
    >
      <svg viewBox={art.viewBox} fill="none" className="block h-full w-full overflow-visible" focusable="false">
        <path
          d={art.path(working)}
          fill={pathFill}
          opacity={variant === "signature" || variant === "milestone" ? 0.94 : 0.78}
        />
        <circle cx={art.x} cy={art.y} r={art.radius} fill={dotFill} />
      </svg>
    </span>
  );
}
