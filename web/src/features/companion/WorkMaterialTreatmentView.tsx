import * as React from "react";
import { Eye, EyeOff, FileText, Folder, ExternalLink } from "lucide-react";
import {
  WorkMaterialError,
  workMaterialErrorMessage,
  type MaterialReceiver,
  type MaterialTreatment,
  type WorkMaterialReceipt,
  type WorkMaterialReference,
} from "@/workMaterialApi";
import { Badge, Button } from "@/design-system/ui";

const RECEIVER_KIND_LABELS: Record<MaterialReceiver["kind"], string> = {
  creation: "Quest 创建草稿",
  manual: "手动创建上下文",
  current: "当前研究工作",
  quest: "当前研究项目",
  request: "求助原始工作",
  acquired: "Agent 自行取得资料的工作",
};

const DISPOSITION_META: Record<
  MaterialTreatment["disposition"],
  { label: string; tone: "committed" | "accent" | "caution" | "cancelled" }
> = {
  adopted: { label: "已采用", tone: "committed" },
  considered: { label: "已考虑", tone: "accent" },
  deferred: { label: "待处理", tone: "caution" },
  not_used: { label: "未采用", tone: "cancelled" },
};

export function MaterialReceivingIdentity({
  receiver,
}: {
  receiver: MaterialReceiver;
}) {
  return (
    <details className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-1.5 text-[12px]">
      <summary className="cursor-pointer font-medium text-mr-ink-secondary">
        材料接收位置 · {RECEIVER_KIND_LABELS[receiver.kind] ?? "当前研究工作"}
      </summary>
      <details className="mt-1.5">
        <summary className="cursor-pointer text-mr-ink-muted">技术详情</summary>
        <pre className="mt-1 m-0 max-h-40 overflow-auto rounded-[8px] bg-mr-surface-muted/70 p-2 font-mono text-[12px] text-mr-ink">
          {JSON.stringify(receiver, null, 2)}
        </pre>
      </details>
    </details>
  );
}

export function MaterialTreatmentFeedbackSection({
  treatments,
}: {
  treatments: readonly MaterialTreatment[];
}) {
  return (
    <section
      aria-label="材料处理反馈"
      className="rounded-[10px] border border-[#D8DCF0] bg-mr-surface-subtle/90 p-2.5 space-y-2 text-[12px]"
    >
      <div className="font-semibold text-mr-ink-secondary">材料处理反馈</div>

      {treatments.length === 0 ? (
        <p className="m-0 text-mr-ink-muted">尚无研究根的材料处理反馈。</p>
      ) : (
        <div className="space-y-2.5">
          {treatments.map((treatment) => {
            const disp = DISPOSITION_META[treatment.disposition];
            return (
              <div
                key={treatment.feedback_ref}
                className="rounded-[9px] border border-mr-divider bg-white p-2.5 space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="font-semibold text-mr-ink">
                    {treatment.processed_by.root_kind} · 根声明：{disp.label}
                  </span>
                  <Badge tone={disp.tone}>{disp.label}</Badge>
                </div>

                <dl className="m-0 space-y-1.5 text-[12px] leading-[1.5]">
                  <div>
                    <dt className="font-medium text-mr-ink-muted">理解</dt>
                    <dd className="m-0 text-mr-ink">{treatment.understanding}</dd>
                  </div>
                  <div>
                    <dt className="font-medium text-mr-ink-muted">
                      对研究安排或判断的影响
                    </dt>
                    <dd className="m-0 text-mr-ink">{treatment.changes}</dd>
                  </div>
                  <div>
                    <dt className="font-medium text-mr-ink-muted">后续工作</dt>
                    <dd className="m-0 text-mr-ink">
                      {treatment.continuing_work}
                    </dd>
                  </div>
                  <div>
                    <dt className="font-medium text-mr-ink-muted">取舍理由</dt>
                    <dd className="m-0 text-mr-ink">{treatment.reasons}</dd>
                  </div>
                  <div>
                    <dt className="font-medium text-mr-ink-muted">依据与限制</dt>
                    <dd className="m-0 text-mr-ink">{treatment.limitations}</dd>
                  </div>
                </dl>

                <div className="border-t border-mr-divider pt-2 space-y-1.5">
                  <div className="font-semibold text-mr-ink-secondary">
                    本次保管选择
                  </div>
                  {treatment.selections.length === 0 ? (
                    <p className="m-0 text-mr-ink-muted">
                      本次未选择正式保管内容。
                    </p>
                  ) : (
                    <ul className="m-0 p-0 list-none space-y-1.5">
                      {treatment.selections.map((selection, idx) => (
                        <li
                          key={`${selection.role_ref}:${idx}`}
                          className="rounded-[8px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-1.5 space-y-1"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-1.5">
                            <span className="font-medium text-mr-ink">
                              {selection.source.kind === "original_file"
                                ? "原件"
                                : "处理结果"}{" "}
                              ·{" "}
                              {selection.custody === "managed"
                                ? "独立保管"
                                : "原位链接"}
                            </span>
                            <a
                              href={`/api/v1/research-assets/${encodeURIComponent(selection.asset_binding.version_ref)}/content`}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 font-medium text-mr-accent-fg-soft hover:underline"
                            >
                              <span>查看保管内容</span>
                              <ExternalLink
                                className="h-3 w-3"
                                aria-hidden="true"
                              />
                            </a>
                          </div>
                          <p className="m-0 text-mr-ink-secondary">
                            {selection.purpose}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <p className="m-0 text-[12px] text-mr-ink-muted">
                  反馈是研究根的声明；采用不表示已独立验证或目标完成。
                </p>

                <details className="text-[12px] text-mr-ink-muted">
                  <summary className="cursor-pointer font-medium hover:text-mr-accent-fg-soft">
                    技术详情
                  </summary>
                  <pre className="mt-1.5 m-0 max-h-48 overflow-auto rounded-[8px] bg-mr-surface-muted/75 p-2 font-mono text-[12px] text-mr-ink">
                    {JSON.stringify(treatment, null, 2)}
                  </pre>
                </details>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

export function WorkMaterialReferencesList({
  receipts,
  onToggleVisibility,
}: {
  receipts: readonly WorkMaterialReceipt[];
  onToggleVisibility?: (
    referenceRef: string,
    visibleToAgents: boolean,
  ) => void | Promise<void>;
}) {
  const [togglingRef, setTogglingRef] = React.useState<string | null>(null);
  const [toggleError, setToggleError] = React.useState<{
    summary: string;
    code: string;
  } | null>(null);

  const references = React.useMemo(() => {
    const dedup = new Map<string, WorkMaterialReference>();
    for (const receipt of receipts) {
      for (const ref of receipt.references) {
        dedup.set(ref.reference_ref, ref);
      }
    }
    return Array.from(dedup.values());
  }, [receipts]);

  if (references.length === 0) return null;

  const handleToggle = async (ref: WorkMaterialReference, nextVisible: boolean) => {
    if (!onToggleVisibility || togglingRef) return;
    setTogglingRef(ref.reference_ref);
    setToggleError(null);
    try {
      await onToggleVisibility(ref.reference_ref, nextVisible);
    } catch (caught) {
      setToggleError({
        summary: workMaterialErrorMessage(caught),
        code: caught instanceof WorkMaterialError ? caught.code : "visibility_update_failed",
      });
    } finally {
      setTogglingRef(null);
    }
  };

  return (
    <div className="space-y-2">
      {references.map((reference) => {
        const visibleToAgents = reference.visible_to_agents !== false;
        const readStatusText =
          reference.read_state === "read" && reference.read_ranges.length > 0
            ? "已保存，存在成功读取的字节范围"
            : reference.read_state === "read"
              ? "已保存，已读取"
              : "已保存，尚未读取";
        const isDir = reference.source.kind === "directory";

        return (
          <article
            key={reference.reference_ref}
            className="server-material-picker__candidate rounded-[11px] border border-mr-divider bg-white p-2.5 space-y-2 text-[12px]"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-start gap-2 min-w-0">
                {isDir ? (
                  <Folder
                    className="mt-0.5 h-4 w-4 text-mr-accent-fg-soft shrink-0"
                    aria-hidden="true"
                  />
                ) : (
                  <FileText
                    className="mt-0.5 h-4 w-4 text-mr-ink-secondary shrink-0"
                    aria-hidden="true"
                  />
                )}
                <div className="min-w-0">
                  <div className="font-semibold text-mr-ink">
                    {readStatusText}
                    {visibleToAgents ? "" : " · 仅人类留存（不对研究公开）"}
                  </div>
                  <code className="block break-all font-mono text-[12px] text-mr-ink-secondary">
                    {reference.source.absolute_path}
                  </code>
                </div>
              </div>

              {onToggleVisibility ? (
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={togglingRef === reference.reference_ref}
                  onClick={() => void handleToggle(reference, !visibleToAgents)}
                  className="h-7 px-2 text-[12px] shrink-0"
                >
                  {visibleToAgents ? (
                    <>
                      <EyeOff className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>设为对研究隐藏</span>
                    </>
                  ) : (
                    <>
                      <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>恢复对研究可见</span>
                    </>
                  )}
                </Button>
              ) : null}
            </div>

            {reference.source.description ? (
              <p className="m-0 text-mr-ink-secondary leading-[1.45]">
                {reference.source.description}
              </p>
            ) : null}

            {reference.availability !== "available" ? (
              <p
                role="status"
                className="m-0 rounded-[8px] bg-mr-caution-bg px-2.5 py-1.5 text-mr-caution-fg"
              >
                {workMaterialErrorMessage(
                  new WorkMaterialError(reference.availability),
                )}
              </p>
            ) : null}

            <div className="text-mr-ink-muted space-y-1">
              <div>
                {reference.source.server.hostname} ·{" "}
                {reference.source.server.platform} · 运行账户{" "}
                {reference.source.server.permission_context}
              </div>
              <div>
                {reference.unexpanded ? "目录未整体展开。" : ""}
                读取记录不代表理解或研究采用。
              </div>
            </div>

            <MaterialReceivingIdentity receiver={reference.receiver} />

            {reference.read_ranges.length > 0 ? (
              <details className="rounded-[9px] border border-mr-divider bg-mr-surface-subtle px-2.5 py-1.5">
                <summary className="cursor-pointer font-medium text-mr-ink-secondary">
                  成功读取范围
                </summary>
                <ul className="mt-1.5 mb-0 pl-4 space-y-1 text-mr-ink-secondary">
                  {reference.read_ranges.map((range, idx) => (
                    <li key={idx}>
                      {range.path || reference.source.absolute_path} · 从字节{" "}
                      {range.offset} 起读取 {range.bytes} 字节
                      {range.actor === "browser"
                        ? " · 浏览器读取"
                        : range.actor
                          ? " · 研究工具读取"
                          : " · 未注明读取者"}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}

            {reference.failures.length > 0 ? (
              <details className="rounded-[9px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-1.5 text-mr-blocker-fg">
                <summary className="cursor-pointer font-medium">
                  来源访问失败记录（{reference.failures.length}）
                </summary>
                <ul className="mt-1.5 mb-0 pl-4 space-y-1">
                  {reference.failures.map((failure, idx) => (
                    <li key={idx}>
                      {failure.path} ·{" "}
                      {workMaterialErrorMessage(
                        new WorkMaterialError(failure.error),
                      )}
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}

            <MaterialTreatmentFeedbackSection
              treatments={reference.treatments ?? []}
            />
          </article>
        );
      })}

      {toggleError ? (
        <div
          role="alert"
          className="rounded-[9px] border border-mr-blocker-border bg-mr-blocker-bg px-2.5 py-2 text-[12px] text-mr-blocker-fg space-y-1"
        >
          <div>{toggleError.summary}</div>
          <details>
            <summary className="cursor-pointer font-medium">技术详情</summary>
            <code className="mt-1 block font-mono text-[12px]">
              {toggleError.code}
            </code>
          </details>
        </div>
      ) : null}
    </div>
  );
}
