/**
 * Parsing and range checks for numeric form fields. The ranges mirror the API's schema (it validates
 * again); messages say what is allowed rather than what is wrong.
 */

export interface NumberRule {
  /** Inclusive lower bound, unless `minExclusive`. */
  min?: number;
  minExclusive?: boolean;
  max?: number;
  integer?: boolean;
  /** Blank is allowed (the value becomes null). */
  optional?: boolean;
}

export type Parsed = { ok: true; value: number | null } | { ok: false; message: string };

function describe(rule: NumberRule): string {
  const kind = rule.integer ? "a whole number" : "a number";
  const { min, max } = rule;
  if (min !== undefined && max !== undefined) {
    return rule.minExclusive
      ? `Enter ${kind} above ${min} and at most ${max}.`
      : `Enter ${kind} from ${min} to ${max}.`;
  }
  if (min !== undefined)
    return `Enter ${kind} ${rule.minExclusive ? "above" : "of at least"} ${min}.`;
  if (max !== undefined) return `Enter ${kind} of at most ${max}.`;
  return `Enter ${kind}.`;
}

/** Parse a field's text against a rule. Accepts a decimal comma ("2,5") as typed in many locales. */
export function parseNumberField(text: string, rule: NumberRule): Parsed {
  const trimmed = text.trim().replace(/\s/g, "");
  if (trimmed === "") {
    return rule.optional ? { ok: true, value: null } : { ok: false, message: describe(rule) };
  }
  const normalised = /^-?\d+,\d+$/.test(trimmed) ? trimmed.replace(",", ".") : trimmed;
  if (!/^-?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(normalised)) {
    return { ok: false, message: describe(rule) };
  }
  const value = Number(normalised);
  if (!Number.isFinite(value)) return { ok: false, message: describe(rule) };
  if (rule.integer && !Number.isInteger(value)) return { ok: false, message: describe(rule) };
  if (rule.min !== undefined && (rule.minExclusive ? value <= rule.min : value < rule.min)) {
    return { ok: false, message: describe(rule) };
  }
  if (rule.max !== undefined && value > rule.max) return { ok: false, message: describe(rule) };
  return { ok: true, value };
}

/** The text a number field starts with: "" for null, otherwise the plain number. */
export function fieldText(value: number | null | undefined): string {
  return value === null || value === undefined || !Number.isFinite(value) ? "" : String(value);
}

/** A ratio (0.95) shown as a percentage field value ("95"), rounded to avoid float noise. */
export function percentText(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return "";
  return String(Math.round(ratio * 100 * 1000) / 1000);
}
