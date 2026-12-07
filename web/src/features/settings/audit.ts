/** Human labels for audit log action codes ("member.role_changed" -> "Member role changed"). */

const SUBJECTS: Record<string, string> = {
  api_key: "API key",
  auth: "Sign-in",
  billing: "Billing",
  export: "Data export",
  invitation: "Invitation",
  member: "Member",
  org: "Organisation",
  user: "User",
};

const OVERRIDES: Record<string, string> = {
  "auth.login_succeeded": "Signed in",
  "auth.login_mfa_pending": "Password accepted, awaiting two-factor code",
  "auth.login_failed": "Sign-in failed",
  "auth.mfa_failed": "Two-factor code rejected",
  "auth.mfa_enabled": "Two-factor authentication turned on",
  "auth.mfa_disabled": "Two-factor authentication turned off",
  "auth.logout": "Signed out",
  "auth.recovery_code_used": "Recovery code used",
  "auth.recovery_codes_regenerated": "Recovery codes regenerated",
  "billing.subscription_changed": "Subscription changed",
  "org.deletion_requested": "Organisation deletion requested",
};

export function auditActionLabel(action: string): string {
  const override = OVERRIDES[action];
  if (override) return override;
  const [subject = "", verb = ""] = action.split(".", 2);
  const subjectLabel = SUBJECTS[subject] ?? subject.replace(/_/g, " ");
  const verbLabel = verb.replace(/_/g, " ");
  const text = `${subjectLabel} ${verbLabel}`.trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : action;
}

/** Compact "key: value" text for an entry's details. */
export function auditDetailsText(details: Record<string, unknown>): string {
  return Object.entries(details)
    .map(([key, value]) => {
      let shown: string;
      if (value === null || value === undefined) shown = "—";
      else if (typeof value === "string") shown = value;
      else if (typeof value === "number" || typeof value === "boolean") shown = String(value);
      else shown = JSON.stringify(value);
      return `${key.replace(/_/g, " ")}: ${shown}`;
    })
    .join(" · ");
}
