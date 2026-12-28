import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@/design-system/tokens.css";
import { SpecimenApp } from "./SpecimenApp";

const rootEl = document.getElementById("specimen-root");
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <SpecimenApp />
    </StrictMode>,
  );
}
