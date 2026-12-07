import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { setCsrfToken } from "../api/csrf";

afterEach(() => {
  cleanup();
  setCsrfToken(null);
  window.sessionStorage.clear();
  window.localStorage.clear();
  document.body.className = "";
  vi.unstubAllGlobals();
});
