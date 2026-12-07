import { act, render, screen } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Dialog } from "./Dialog";
import { ToastProvider } from "./Toast";
import { useToast, type ToastApi } from "./ToastContext";

const captured: { api: ToastApi | null } = { api: null };
function Capture() {
  const api = useToast();
  useEffect(() => {
    captured.api = api;
  }, [api]);
  return null;
}

afterEach(() => {
  vi.useRealTimers();
});

describe("toasts", () => {
  it("announces confirmations politely and dismisses them after a while", () => {
    vi.useFakeTimers();
    render(
      <ToastProvider>
        <Capture />
      </ToastProvider>,
    );
    act(() => {
      captured.api?.show({ tone: "success", title: "Saved" });
    });
    expect(screen.getByRole("status")).toHaveTextContent("Saved");
    act(() => {
      vi.advanceTimersByTime(6500);
    });
    expect(screen.queryByText("Saved")).not.toBeInTheDocument();
  });

  it("keeps failures in the assertive region until dismissed", () => {
    vi.useFakeTimers();
    render(
      <ToastProvider>
        <Capture />
      </ToastProvider>,
    );
    act(() => {
      captured.api?.show({ tone: "danger", title: "Couldn't save", description: "Try again." });
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't save");
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(screen.getByText("Couldn't save")).toBeInTheDocument();
    act(() => {
      screen.getByRole("button", { name: "Dismiss: Couldn't save" }).click();
    });
    expect(screen.queryByText("Couldn't save")).not.toBeInTheDocument();
  });

  it("keeps the live regions announceable while a modal dialog makes the page inert", () => {
    render(
      <ToastProvider>
        <Capture />
        <p>Page content</p>
        <Dialog open onClose={() => undefined} title="Confirm">
          <p>Body</p>
        </Dialog>
      </ToastProvider>,
    );
    // The dialog did make the page inert...
    expect(screen.getByText("Page content").closest("[inert]")).not.toBeNull();
    act(() => {
      captured.api?.show({ tone: "success", title: "Member removed" });
    });
    // ...but a confirmation raised meanwhile is in a region assistive technology can still hear.
    const region = screen.getByRole("status", { hidden: true });
    expect(region).toHaveTextContent("Member removed");
    expect(region.closest("[inert]")).toBeNull();
  });
});
