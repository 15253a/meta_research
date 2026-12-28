import * as React from "react";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { cn } from "@/design-system/lib/cn";

export const Tabs = TabsPrimitive.Root;

export const TabsList = React.forwardRef<
  React.ComponentRef<typeof TabsPrimitive.List>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.List>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.List
    ref={ref}
    className={cn(
      "inline-flex flex-wrap items-center gap-1 rounded-[12px] border border-mr-border bg-mr-surface-muted/85 p-1 text-mr-ink-secondary",
      className,
    )}
    {...props}
  />
));
TabsList.displayName = "TabsList";

export const TabsTrigger = React.forwardRef<
  React.ComponentRef<typeof TabsPrimitive.Trigger>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.Trigger
    ref={ref}
    className={cn(
      "inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-[9px] px-3 py-1.5",
      "text-[13px] leading-[1.4] font-medium text-mr-ink-secondary cursor-pointer transition-[background-color,color,box-shadow] duration-150",
      "hover:text-mr-accent-fg-soft hover:bg-mr-surface/65",
      "data-[state=active]:bg-mr-surface data-[state=active]:text-mr-accent-fg-soft data-[state=active]:font-semibold data-[state=active]:shadow-[0_2px_8px_rgba(64,61,137,0.08)]",
      "disabled:pointer-events-none disabled:opacity-50",
      "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
      className,
    )}
    {...props}
  />
));
TabsTrigger.displayName = "TabsTrigger";

export const TabsContent = React.forwardRef<
  React.ComponentRef<typeof TabsPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof TabsPrimitive.Content>
>(({ className, ...props }, ref) => (
  <TabsPrimitive.Content
    ref={ref}
    className={cn(
      "mt-3.5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
      className,
    )}
    {...props}
  />
));
TabsContent.displayName = "TabsContent";
