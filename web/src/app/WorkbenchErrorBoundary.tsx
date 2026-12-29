import * as React from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/design-system/ui";

type ErrorBoundaryState = {
  hasError: boolean;
  message: string;
};

export class WorkbenchErrorBoundary extends React.Component<
  { children: React.ReactNode },
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { hasError: false, message: "" };

  static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    const message =
      error instanceof Error && error.message
        ? error.message
        : "界面渲染遇到未预期异常";
    return { hasError: true, message };
  }

  componentDidCatch(error: unknown) {
    // Keep console visibility for diagnostics without exposing secrets.
    console.error("[MetaResearch] WorkbenchErrorBoundary caught error:", error);
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }
    return (
      <main
        role="alert"
        className="flex min-h-screen items-center justify-center bg-mr-canvas px-6 py-12 text-mr-ink"
      >
        <section className="w-full max-w-lg rounded-[18px] border border-mr-blocker-border bg-white p-6 shadow-sm space-y-4">
          <div className="flex items-start gap-3">
            <AlertTriangle className="h-5 w-5 text-mr-blocker-fg shrink-0 mt-0.5" aria-hidden="true" />
            <div className="space-y-1">
              <h1 className="m-0 text-[16px] font-semibold text-mr-ink">
                页面显示遇到问题，研究任务仍在后台安全运行
              </h1>
              <p className="m-0 text-[13px] leading-[1.6] text-mr-ink-secondary">
                你可以重新加载当前界面以恢复视图；已保存的研究记录与后台进度不会受到影响。
              </p>
            </div>
          </div>
          <details className="rounded-[10px] border border-mr-divider bg-mr-surface-subtle px-3 py-2 text-[12px] text-mr-ink-muted">
            <summary className="cursor-pointer font-medium text-mr-ink-secondary select-none">
              技术详情
            </summary>
            <p className="mt-1.5 mb-0 font-mono break-all">{this.state.message}</p>
          </details>
          <div className="flex items-center gap-2">
            <Button
              variant="primary"
              size="sm"
              onClick={() => window.location.reload()}
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>刷新页面</span>
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => this.setState({ hasError: false, message: "" })}
            >
              <span>尝试恢复当前视图</span>
            </Button>
          </div>
        </section>
      </main>
    );
  }
}
