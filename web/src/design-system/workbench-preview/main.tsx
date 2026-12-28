import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@/design-system/tokens.css";
import "./preview.css";
import { TooltipProvider } from "@/design-system/ui";
import { WorkbenchPreviewApp } from "./WorkbenchPreviewApp";

const rootEl = document.getElementById("workbench-preview-root");
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <TooltipProvider delayDuration={250}>
        <WorkbenchPreviewApp />
      </TooltipProvider>
    </StrictMode>,
  );
}
