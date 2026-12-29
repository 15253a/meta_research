import * as React from "react";
import { cn } from "@/design-system/lib/cn";

export function Skeleton({
  className,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      aria-hidden="true"
      className={cn("mr-skeleton-shimmer rounded-[10px]", className)}
      {...props}
    />
  );
}
