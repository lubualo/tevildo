"use client";

import { useSyncExternalStore } from "react";

/** Tailwind's `md` breakpoint (48rem): dialogs from here up, drawers below. */
export const DESKTOP_QUERY = "(min-width: 48rem)";

/**
 * Whether a CSS media query matches. On the server (and the first client
 * render) it reports `serverDefault`, so hydration never mismatches.
 */
export function useMediaQuery(query: string, serverDefault = true): boolean {
  return useSyncExternalStore(
    (onChange) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    () => window.matchMedia(query).matches,
    () => serverDefault,
  );
}
