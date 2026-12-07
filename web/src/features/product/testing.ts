/**
 * Unit-test helpers for the product screens: a signed-in mock API, a fake XMLHttpRequest that routes
 * uploads through the mocked fetch (so upload progress can be tested), and download capture. The
 * payload builders live in fixtures.ts and are re-exported here.
 */
import { vi } from "vitest";

import type { Role } from "../../api/types";
import { ORG_A, makeMe, membership } from "../../test/fixtures";
import { json, mockApi, type Handler } from "../../test/mockApi";
import { MEMBERS } from "./fixtures";

export * from "./fixtures";

/** A signed-in member of ORG_A with `role`, plus the members list and any extra routes. */
export function signedIn(role: Role, routes: Record<string, Handler> = {}) {
  return mockApi({
    "GET /api/v1/auth/me": () => json(200, makeMe([membership(ORG_A, role)])),
    "GET /api/v1/orgs/:org/members": () => json(200, MEMBERS),
    ...routes,
  });
}

/**
 * A minimal XMLHttpRequest that sends through the (mocked) global fetch, reporting upload progress in
 * two steps. Install with `vi.stubGlobal("XMLHttpRequest", FakeXhr)`.
 */
export class FakeXhr {
  static last: FakeXhr | null = null;
  /** The FormData as sent (jsdom Files don't survive serialisation through the fetch implementation). */
  body: FormData | null = null;
  method = "GET";
  url = "";
  headers = new Headers();
  status = 0;
  statusText = "";
  responseText = "";
  private responseHeaders = "";
  upload: {
    onprogress:
      ((event: { loaded: number; total: number; lengthComputable: boolean }) => void) | null;
  } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;

  open(method: string, url: string): void {
    this.method = method;
    this.url = url;
    FakeXhr.last = this;
  }

  setRequestHeader(name: string, value: string): void {
    this.headers.set(name, value);
  }

  getAllResponseHeaders(): string {
    return this.responseHeaders;
  }

  abort(): void {
    this.onabort?.();
  }

  send(body: FormData): void {
    this.body = body;
    const file = body.get("file");
    const total = file instanceof Blob ? file.size : 0;
    this.upload.onprogress?.({ loaded: Math.floor(total / 2), total, lengthComputable: true });
    void (async () => {
      try {
        const response = await fetch(
          new Request(this.url, { method: this.method, headers: this.headers, body }),
        );
        this.upload.onprogress?.({ loaded: total, total, lengthComputable: true });
        this.status = response.status;
        this.statusText = response.statusText;
        this.responseText = await response.text();
        this.responseHeaders = [...response.headers.entries()]
          .map(([k, v]) => `${k}: ${v}`)
          .join("\r\n");
        this.onload?.();
      } catch {
        this.onerror?.();
      }
    })();
  }
}

/** Captures files the app saves (object URL + anchor click) instead of letting jsdom navigate. */
export function captureDownloads() {
  const blobs: Blob[] = [];
  const names: string[] = [];
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: (blob: Blob) => {
      blobs.push(blob);
      return `blob:download-${blobs.length}`;
    },
  });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => undefined });
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
    this: HTMLAnchorElement,
  ) {
    names.push(this.download);
  });
  return {
    blobs,
    names,
    click,
    restore: () => {
      Reflect.deleteProperty(URL, "createObjectURL");
      Reflect.deleteProperty(URL, "revokeObjectURL");
    },
  };
}

/** The text of a Blob from either jsdom (FileReader) or the fetch implementation (Blob.text). */
export function blobText(blob: Blob): Promise<string> {
  if (typeof (blob as Partial<Blob>).text === "function") return blob.text();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => reject(reader.error ?? new Error("read failed"));
    reader.readAsText(blob);
  });
}
