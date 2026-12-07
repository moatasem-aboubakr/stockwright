import { vi } from "vitest";

/**
 * Make `Intl.DateTimeFormat` default to `timeZone` (as a browser in that zone would) for the rest of the
 * test; setup.ts restores the real `Intl` afterwards. Node fixes its zone at start-up, so assigning
 * process.env.TZ inside a test does not work.
 */
export function useBrowserTimeZone(timeZone: string): void {
  const RealDateTimeFormat = Intl.DateTimeFormat;
  function DateTimeFormat(locales?: string | string[], options?: Intl.DateTimeFormatOptions) {
    return new RealDateTimeFormat(locales, { ...options, timeZone: options?.timeZone ?? timeZone });
  }
  DateTimeFormat.supportedLocalesOf =
    RealDateTimeFormat.supportedLocalesOf.bind(RealDateTimeFormat);
  // Intl's members are not enumerable, so inherit them rather than spreading.
  vi.stubGlobal("Intl", Object.assign(Object.create(Intl) as typeof Intl, { DateTimeFormat }));
}
