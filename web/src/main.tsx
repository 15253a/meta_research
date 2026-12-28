import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@/design-system/tokens.css";
import "@/design-system/workbench.css";
import { TooltipProvider } from "@/design-system/ui";
import { AppShell } from "@/app/AppShell";
import { WorkbenchErrorBoundary } from "@/app/WorkbenchErrorBoundary";

if (window.location.pathname === "/auth/launch") {
  window.history.replaceState(null, "", "/");
}

const rootEl = document.getElementById("root");
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <WorkbenchErrorBoundary>
        <TooltipProvider delayDuration={250}>
          <AppShell />
        </TooltipProvider>
      </WorkbenchErrorBoundary>
    </StrictMode>,
  );
}
