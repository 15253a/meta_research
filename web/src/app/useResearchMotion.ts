import { useCallback, useEffect, useState } from "react";

const STORAGE_KEY = "meta-research:still-picture";

function readInitialStillPreference(): boolean {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored === "1" || stored === "true") return true;
    if (stored === "0" || stored === "false") return false;
  } catch {
    // ignore storage restrictions
  }
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }
  return false;
}

export function useResearchMotion() {
  const [stillMotion, setStillMotion] = useState<boolean>(readInitialStillPreference);
  const [pageHidden, setPageHidden] = useState<boolean>(
    typeof document !== "undefined" ? document.hidden : false,
  );

  useEffect(() => {
    const onVisibility = () => setPageHidden(document.hidden);
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, []);

  const effectiveStill = stillMotion || pageHidden;

  useEffect(() => {
    document.documentElement.dataset.researchMotion = effectiveStill ? "still" : "enabled";
  }, [effectiveStill]);

  const toggleStillMotion = useCallback(() => {
    setStillMotion((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(STORAGE_KEY, next ? "1" : "0");
      } catch {
        // ignore storage errors
      }
      return next;
    });
  }, []);

  return {
    stillMotion: effectiveStill,
    userStillMotion: stillMotion,
    toggleStillMotion,
  };
}
