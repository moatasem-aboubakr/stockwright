/** A short, human description of a User-Agent string ("Firefox on macOS"); never exact versions. */

// Order matters: Edge and Opera also say "Chrome", Chrome also says "Safari".
const BROWSERS: readonly [needle: string, name: string][] = [
  ["Edg/", "Edge"],
  ["OPR/", "Opera"],
  ["Firefox/", "Firefox"],
  ["Chrome/", "Chrome"],
  ["Safari/", "Safari"],
];

const SYSTEMS: readonly [needles: readonly string[], name: string][] = [
  [["iPhone", "iPad", "iPod"], "iOS"],
  [["Android"], "Android"],
  [["Windows"], "Windows"],
  [["Mac OS X", "Macintosh"], "macOS"],
  [["Linux"], "Linux"],
];

export function describeUserAgent(ua: string | null | undefined): string {
  if (!ua) return "Unknown device";
  const browser =
    BROWSERS.find(([needle]) => ua.includes(needle))?.[1] ??
    (/curl|python|httpx|node/i.test(ua) ? "Script" : "Browser");
  const os = SYSTEMS.find(([needles]) => needles.some((needle) => ua.includes(needle)))?.[1];
  return os ? `${browser} on ${os}` : browser;
}
