import * as React from "react";
import { Check, ChevronRight, Copy } from "lucide-react";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/design-system/ui/collapsible";
import { cn } from "@/design-system/lib/cn";

export type TechnicalField = {
  label: string;
  value: string | number | null | undefined;
};

export type TechnicalDetailsFoldProps = {
  /** Fold trigger label; defaults to unified "技术详情". */
  label?: string;
  /** Structured technical identifiers (e.g., request_ref, revision, reason_code). */
  fields?: readonly TechnicalField[];
  /** Optional raw JSON object or string payload to display in an overflow-safe code block. */
  payload?: unknown;
  /** Optional left-side content sharing the same footer row while expanded panel spans full width below. */
  leading?: React.ReactNode;
  defaultOpen?: boolean;
  className?: string;
};

/** Unified Lumen "技术详情" fold converging internal *_ref, revisions, reason codes, and raw JSON. */
export function TechnicalDetailsFold({
  label = "技术详情",
  fields = [],
  payload,
  leading,
  defaultOpen = false,
  className,
}: TechnicalDetailsFoldProps) {
  const [open, setOpen] = React.useState(defaultOpen);
  const [copied, setCopied] = React.useState(false);

  const visibleFields = fields.filter(
    (f) => f.value !== null && f.value !== undefined && String(f.value).trim() !== "",
  );

  const serializedPayload = React.useMemo(() => {
    if (payload === undefined || payload === null) return null;
    if (typeof payload === "string") return payload;
    try {
      return JSON.stringify(payload, null, 2);
    } catch {
      return String(payload);
    }
  }, [payload]);

  const handleCopy = async () => {
    const textToCopy =
      serializedPayload ??
      visibleFields.map((f) => `${f.label}: ${String(f.value)}`).join("\n");
    if (!textToCopy || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(textToCopy);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard write may be unavailable in restricted contexts.
    }
  };

  const hasDetails = visibleFields.length > 0 || Boolean(serializedPayload);
  if (!hasDetails && !leading) {
    return null;
  }

  if (!hasDetails) {
    return <div className={cn("min-w-0", className)}>{leading}</div>;
  }

  const trigger = (
    <CollapsibleTrigger
      type="button"
      className={cn(
        "inline-flex items-center gap-1 rounded-[8px] px-2 py-1 text-[12px] leading-[1.35] font-medium shrink-0",
        "text-mr-ink-muted hover:bg-mr-accent-soft/80 hover:text-mr-accent-fg-soft transition-colors cursor-pointer",
        "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-mr-accent",
      )}
    >
      <ChevronRight
        aria-hidden="true"
        className={cn(
          "h-3.5 w-3.5 shrink-0 text-mr-ink-muted transition-transform duration-150",
          open && "rotate-90 text-mr-accent-fg-soft",
        )}
      />
      <span>{label}</span>
    </CollapsibleTrigger>
  );

  return (
    <Collapsible open={open} onOpenChange={setOpen} className={cn("min-w-0", className)}>
      {leading ? (
        <div className="flex flex-wrap items-center justify-between gap-2 min-w-0">
          <div className="min-w-0 flex-1">{leading}</div>
          {trigger}
        </div>
      ) : (
        <div className="inline-flex items-center">{trigger}</div>
      )}

      <CollapsibleContent className="mt-2.5 rounded-[12px] border border-mr-divider bg-mr-surface-subtle p-3.5 min-w-0">
        {visibleFields.length > 0 ? (
          <dl className="m-0 grid grid-cols-1 gap-x-4 gap-y-1.5 sm:grid-cols-2 text-[12px] leading-[1.45]">
            {visibleFields.map((field) => (
              <div key={field.label} className="flex flex-wrap items-baseline gap-x-2 min-w-0">
                <dt className="shrink-0 text-mr-ink-muted">{field.label}</dt>
                <dd className="m-0 min-w-0 break-all font-mono text-[12px] text-mr-ink mr-tabular">
                  {String(field.value)}
                </dd>
              </div>
            ))}
          </dl>
        ) : null}

        {serializedPayload ? (
          <div
            className={cn(
              "relative min-w-0",
              visibleFields.length > 0 && "mt-2.5 pt-2.5 border-t border-mr-divider",
            )}
          >
            <div className="mb-1.5 flex items-center justify-between gap-2">
              <span className="text-[12px] text-mr-ink-muted">原始记录</span>
              <button
                type="button"
                onClick={() => void handleCopy()}
                className="inline-flex items-center gap-1 rounded-[7px] px-2 py-0.5 text-[12px] text-mr-ink-secondary hover:bg-mr-accent-soft hover:text-mr-accent-fg-soft cursor-pointer transition-colors"
              >
                {copied ? (
                  <>
                    <Check className="h-3 w-3 text-mr-committed-fg" aria-hidden="true" />
                    <span>已复制</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" aria-hidden="true" />
                    <span>复制</span>
                  </>
                )}
              </button>
            </div>
            <pre className="m-0 max-h-60 overflow-auto rounded-[8px] bg-mr-surface-muted/65 p-3 font-mono text-[12px] leading-[1.55] text-mr-ink">
              {serializedPayload}
            </pre>
          </div>
        ) : null}
      </CollapsibleContent>
    </Collapsible>
  );
}
