import { useLayoutEffect, useRef, useState, type RefObject } from "react";

/**
 * The content width of an element, tracked with ResizeObserver. Falls back to `initialWidth` where
 * ResizeObserver is unavailable (old browsers, unit-test DOMs).
 */
export function useElementWidth<T extends HTMLElement>(
  initialWidth: number,
): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(initialWidth);

  useLayoutEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === "undefined") return undefined;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const next = Math.floor(entry.contentRect.width);
      if (next > 0) setWidth(next);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return [ref, width];
}
