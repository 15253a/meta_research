import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@/design-system/tokens.css";
import { TooltipProvider } from "@/design-system/ui";
import { MetaTrace } from "@/design-system/mr";

if (window.location.pathname === "/auth/launch") {
  window.history.replaceState(null, "", "/");
}

function MetaResearchShell() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-mr-canvas px-6 py-12 text-mr-ink">
      <section
        aria-labelledby="mr-shell-title"
        className="w-full max-w-lg rounded-2xl border border-mr-border bg-mr-surface p-8 shadow-sm"
      >
        <div className="flex items-center gap-3">
          <MetaTrace variant="signature" />
          <div>
            <p className="text-xs font-medium tracking-wide text-mr-ink-muted">
              Meta Research
            </p>
            <h1 id="mr-shell-title" className="text-lg font-semibold text-mr-ink">
              研究工作台正在接入新界面
            </h1>
          </div>
        </div>
        <p className="mt-4 text-sm leading-6 text-mr-ink-secondary">
          旧版前端壳层已移除，当前入口已切换至新版设计系统骨架，等待后续工作台模块逐批接入真实研究状态。
        </p>
      </section>
    </main>
  );
}

const rootEl = document.getElementById("root");
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <TooltipProvider delayDuration={250}>
        <MetaResearchShell />
      </TooltipProvider>
    </StrictMode>,
  );
}
