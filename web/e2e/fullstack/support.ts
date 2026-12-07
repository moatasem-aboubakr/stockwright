/**
 * Helpers for the full-stack specs: they run against the real API and worker started by
 * scripts/e2e_stack.py, which passes the connection details in the environment (see that script).
 */
import { createHmac, randomBytes } from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

function env(name: string): string | null {
  const value = process.env[name]?.trim();
  return value === undefined || value === "" ? null : value;
}

/** The seeded demo tenant's owner (set by e2e_stack.py, and by CI's compose job). */
export const DEMO = {
  email: env("STOCKWRIGHT_E2E_EMAIL"),
  password: env("STOCKWRIGHT_E2E_PASSWORD"),
  orgId: env("STOCKWRIGHT_E2E_ORG_ID"),
};

/** The file e-mail outbox of the stack; only a local stack (e2e_stack.py) exposes it. */
export const OUTBOX = env("STOCKWRIGHT_E2E_OUTBOX");

export function requireDemo(): { email: string; password: string } {
  test.skip(
    DEMO.email === null || DEMO.password === null,
    "needs STOCKWRIGHT_E2E_EMAIL and STOCKWRIGHT_E2E_PASSWORD (the seeded demo owner)",
  );
  return { email: DEMO.email ?? "", password: DEMO.password ?? "" };
}

export function requireOutbox(): string {
  test.skip(OUTBOX === null, "needs STOCKWRIGHT_E2E_OUTBOX (run through scripts/e2e_stack.py)");
  return OUTBOX ?? "";
}

/** A unique address per run on the reserved example.com domain. */
export function uniqueEmail(who: string): string {
  return `${who}.${randomBytes(4).toString("hex")}@example.com`;
}

/** A random password that passes the policy (length, not a common password). */
export function newPassword(): string {
  return `Sw-${randomBytes(15).toString("base64url")}`;
}

// --- e-mail outbox ----------------------------------------------------------------------------------------

interface OutboxMessage {
  to: string;
  subject: string;
  body: string;
}

function decodeQuotedPrintable(text: string): string {
  const bytes: number[] = [];
  const soft = text.replace(/=\r?\n/g, "");
  for (let i = 0; i < soft.length; i += 1) {
    const ch = soft[i] ?? "";
    const hex = soft.slice(i + 1, i + 3);
    if (ch === "=" && /^[0-9A-F]{2}$/i.test(hex)) {
      bytes.push(parseInt(hex, 16));
      i += 2;
    } else {
      bytes.push(...Buffer.from(ch, "utf8"));
    }
  }
  return Buffer.from(bytes).toString("utf8");
}

/** Minimal parser for the single-part text/plain messages the file outbox writes. */
export function parseMessage(raw: string): OutboxMessage {
  const split = raw.search(/\r?\n\r?\n/);
  const head = raw.slice(0, split).replace(/\r?\n[ \t]+/g, " ");
  const body = raw.slice(split).replace(/^\r?\n\r?\n/, "");
  const header = (name: string) =>
    new RegExp(`^${name}:\\s*(.*)$`, "im").exec(head)?.[1]?.trim() ?? "";
  const encoding = header("Content-Transfer-Encoding").toLowerCase();
  const decoded =
    encoding === "quoted-printable"
      ? decodeQuotedPrintable(body)
      : encoding === "base64"
        ? Buffer.from(body, "base64").toString("utf8")
        : body;
  return { to: header("To"), subject: header("Subject"), body: decoded };
}

/** Waits for the newest message to `to` whose subject matches (the worker sends e-mail as jobs). */
export async function waitForMail(to: string, subject: RegExp): Promise<OutboxMessage> {
  const outbox = requireOutbox();
  let found: OutboxMessage | undefined;
  await expect
    .poll(
      async () => {
        let names: string[];
        try {
          names = (await readdir(outbox)).filter((n) => n.endsWith(".eml")).sort();
        } catch {
          return false;
        }
        for (const name of names.reverse()) {
          const message = parseMessage(await readFile(join(outbox, name), "utf8"));
          if (message.to === to && subject.test(message.subject)) {
            found = message;
            return true;
          }
        }
        return false;
      },
      { timeout: 30_000, message: `e-mail to ${to} matching ${String(subject)}` },
    )
    .toBe(true);
  if (!found) throw new Error("unreachable");
  return found;
}

/** The app link of a message (e.g. "/verify-email#token=..."), as a path for page.goto. */
export function linkIn(message: OutboxMessage, path: string): string {
  const match = new RegExp(`https?://[^/\\s]+(${path}#token=[A-Za-z0-9_-]+)`).exec(message.body);
  if (!match?.[1]) throw new Error(`no ${path} link in "${message.subject}"`);
  return match[1];
}

// --- TOTP (RFC 6238: HMAC-SHA1, 6 digits, 30 s) ---------------------------------------------------------

function base32Decode(text: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const clean = text.replace(/[\s=]/g, "").toUpperCase();
  let bits = 0;
  let value = 0;
  const out: number[] = [];
  for (const ch of clean) {
    const index = alphabet.indexOf(ch);
    if (index < 0) throw new Error(`not base32: ${ch}`);
    value = (value << 5) | index;
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(out);
}

export function totpStep(now = Date.now()): number {
  return Math.floor(now / 1000 / 30);
}

export function totp(secret: string, step: number): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const offset = (digest[digest.length - 1] ?? 0) & 0x0f;
  const code = (digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return String(code).padStart(6, "0");
}

// --- journeys ------------------------------------------------------------------------------------------

export async function signIn(page: Page, email: string, password: string): Promise<void> {
  await page.goto("/sign-in");
  await page.getByLabel("E-mail address").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

/** Signs in and waits until the app shell (a signed-in page) is shown. */
export async function signInToApp(page: Page, email: string, password: string): Promise<void> {
  await signIn(page, email, password);
  await expect(page.getByRole("button", { name: /^Account:/ })).toBeVisible();
}

type Cookies = Awaited<ReturnType<ReturnType<Page["context"]>["cookies"]>>;
let demoCookies: Cookies | null = null;

/**
 * Signs the page in as the demo owner. The session cookie is reused by later tests of the same worker, so a
 * run stays far below the per-account sign-in rate limit (10 per 15 minutes).
 */
export async function signInAsDemo(page: Page): Promise<void> {
  const demo = requireDemo();
  if (demoCookies) {
    await page.context().addCookies(demoCookies);
    const me = await page.request.get("/api/v1/auth/me");
    if (me.ok()) return;
    demoCookies = null;
  }
  await signInToApp(page, demo.email, demo.password);
  demoCookies = await page.context().cookies();
}

export async function signOut(page: Page): Promise<void> {
  const menu = page.locator(".sw-user-menu");
  await menu.getByRole("button", { name: /^Account:/ }).click();
  await menu.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
}

/** Signs up through the form and confirms the address with the link from the outbox. */
export async function signUpAndVerify(
  page: Page,
  user: { name: string; email: string; password: string },
  next?: string,
): Promise<void> {
  await page.goto(next ? `/sign-up?next=${encodeURIComponent(next)}` : "/sign-up");
  await page.getByLabel("Your name").fill(user.name);
  await page.getByLabel("Work e-mail address").fill(user.email);
  await page.getByLabel("Password", { exact: true }).fill(user.password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Check your inbox" })).toBeVisible();
  const mail = await waitForMail(user.email, /Confirm your Stockwright e-mail address/);
  await page.goto(linkIn(mail, "/verify-email"));
  await expect(page.getByText("Your e-mail address is confirmed.")).toBeVisible();
}

/** No element may make the page scroll sideways (WCAG 1.4.10 reflow at 320 CSS px and up). */
export async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

/**
 * Text that should stay on one line but breaks: button labels (an icon after the text dropping to a second
 * line) and dates in tables ("Sep 5," over "2011"). Returns the offending texts.
 */
export async function brokenLines(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const out: string[] = [];
    for (const label of Array.from(document.querySelectorAll<HTMLElement>(".sw-button__label"))) {
      if (label.getClientRects().length === 0) continue;
      const fontSize = parseFloat(getComputedStyle(label).fontSize);
      if (label.getBoundingClientRect().height > 1.6 * fontSize)
        out.push(`button: ${label.textContent.trim()}`);
    }
    for (const time of Array.from(document.querySelectorAll<HTMLElement>("table time"))) {
      if (time.getClientRects().length > 1) out.push(`date: ${time.textContent.trim()}`);
    }
    return out;
  });
}

/**
 * An unsafe API request with the signed-in page's session, as the SPA sends it: the CSRF token from
 * /auth/me and the app's Origin (the API rejects cross-origin writes before anything else).
 */
export async function apiWrite(
  page: Page,
  method: "POST" | "DELETE",
  path: string,
  data?: unknown,
): Promise<{ status: number; code: string | null; body: unknown }> {
  const me = (await (await page.request.get("/api/v1/auth/me")).json()) as { csrf_token: string };
  const origin = new URL(
    page.url().startsWith("http") ? page.url() : (process.env.PLAYWRIGHT_BASE_URL ?? ""),
  ).origin;
  const response = await page.request.fetch(`/api/v1${path}`, {
    method,
    headers: { "X-CSRF-Token": me.csrf_token, Origin: origin },
    ...(data === undefined ? {} : { data }),
  });
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  // Error answers are {"error": {"code": ...}}; a job's "error" field is a string or null.
  const error = response.ok() ? null : (body as { error?: { code?: unknown } } | null)?.error;
  const code = typeof error?.code === "string" ? error.code : null;
  return { status: response.status(), code, body };
}
