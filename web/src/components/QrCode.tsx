/**
 * A QR code drawn as SVG in the browser (qrcode-generator, MIT). Nothing leaves the page: the encoded
 * value (an otpauth:// URI containing the MFA secret) is never sent to an external service.
 * Always dark modules on white with a 4-module quiet zone, whatever the theme, so scanners read it.
 */
import qrcode from "qrcode-generator";
import { useMemo } from "react";

const QUIET_ZONE = 4;

/** The SVG path of the dark modules of `value`, plus the size of the module grid including margins. */
export function qrPath(value: string): { path: string; size: number } {
  const qr = qrcode(0, "M");
  qr.addData(value);
  qr.make();
  const count = qr.getModuleCount();
  const parts: string[] = [];
  for (let row = 0; row < count; row += 1) {
    for (let col = 0; col < count; col += 1) {
      if (qr.isDark(row, col)) parts.push(`M${col + QUIET_ZONE} ${row + QUIET_ZONE}h1v1h-1z`);
    }
  }
  return { path: parts.join(""), size: count + QUIET_ZONE * 2 };
}

export function QrCode({
  value,
  label,
  size = 192,
}: {
  value: string;
  label: string;
  size?: number;
}) {
  const { path, size: modules } = useMemo(() => qrPath(value), [value]);
  return (
    <svg
      className="sw-qr"
      role="img"
      aria-label={label}
      width={size}
      height={size}
      viewBox={`0 0 ${modules} ${modules}`}
      shapeRendering="crispEdges"
    >
      <rect width={modules} height={modules} fill="#ffffff" />
      <path d={path} fill="#000000" />
    </svg>
  );
}
