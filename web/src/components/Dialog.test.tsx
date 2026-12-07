import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { ConfirmDialog } from "./ConfirmDialog";
import { Dialog } from "./Dialog";

function Harness({ dismissible = true }: { dismissible?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <main id="app">
        <button type="button" onClick={() => setOpen(true)}>
          Open
        </button>
      </main>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Rename"
        description="Pick a new name."
        dismissible={dismissible}
        footer={<button type="button">Save</button>}
      >
        <input aria-label="Name" />
      </Dialog>
    </>
  );
}

describe("Dialog", () => {
  it("is a labelled modal that focuses its first field and makes the page inert", async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole("button", { name: "Open" }));
    const dialog = screen.getByRole("dialog", { name: "Rename" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog).toHaveAccessibleDescription("Pick a new name.");
    expect(screen.getByLabelText("Name")).toHaveFocus();
    expect(document.getElementById("app")?.closest("[inert]")).not.toBeNull();
    expect(document.body).toHaveClass("sw-scroll-locked");
  });

  it("traps Tab inside and closes on Escape, returning focus to the opener", async () => {
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Open" });
    await userEvent.click(opener);
    await userEvent.tab(); // close button (header) comes after? order: close, input, save
    await userEvent.tab();
    await userEvent.tab();
    await userEvent.tab();
    expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(true);
    await userEvent.tab({ shift: true });
    expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(true);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
    expect(document.querySelector("[inert]")).toBeNull();
    expect(document.body).not.toHaveClass("sw-scroll-locked");
  });

  it("places focus again when content swapped in place removes the focused element", async () => {
    function Swapping() {
      const [done, setDone] = useState(false);
      const [open, setOpen] = useState(true);
      if (!open) return null;
      return done ? (
        <Dialog
          open
          onClose={() => setOpen(false)}
          title="Saved"
          footer={
            <button key="done" type="button" data-autofocus="" onClick={() => setOpen(false)}>
              Done
            </button>
          }
        />
      ) : (
        <Dialog
          open
          onClose={() => setOpen(false)}
          title="Save?"
          footer={
            <button key="save" type="button" data-autofocus="" onClick={() => setDone(true)}>
              Save
            </button>
          }
        />
      );
    }
    render(<Swapping />);
    const dialog = screen.getByRole("dialog", { name: "Save?" });
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    // React keeps the same dialog element; the Save button that held focus is removed (the keys stop
    // React reusing its DOM node for Done, as it does for differently shaped content in real dialogs).
    expect(screen.getByRole("dialog", { name: "Saved" })).toBe(dialog);
    expect(screen.getByRole("button", { name: "Done" })).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("ignores Escape while not dismissible", async () => {
    render(<Harness dismissible={false} />);
    await userEvent.click(screen.getByRole("button", { name: "Open" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close" })).not.toBeInTheDocument();
  });
});

describe("ConfirmDialog", () => {
  it("starts on Cancel for destructive actions and closes after the action succeeds", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    const onClose = vi.fn();
    render(
      <ConfirmDialog
        open
        onClose={onClose}
        onConfirm={onConfirm}
        title="Revoke key?"
        confirmLabel="Revoke"
      >
        <p>Requests fail immediately.</p>
      </ConfirmDialog>,
    );
    expect(screen.getByRole("alertdialog", { name: "Revoke key?" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    await userEvent.click(screen.getByRole("button", { name: "Revoke" }));
    expect(onConfirm).toHaveBeenCalledOnce();
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("requires the confirmation text before enabling the action", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(
      <ConfirmDialog
        open
        onClose={() => undefined}
        onConfirm={onConfirm}
        title="Delete Acme?"
        confirmLabel="Delete"
        confirmText="acme"
      />,
    );
    const confirm = screen.getByRole("button", { name: "Delete" });
    expect(confirm).toBeDisabled();
    const input = screen.getByLabelText(/Type acme to confirm/);
    expect(input).toHaveFocus();
    await userEvent.type(input, "acm");
    expect(confirm).toBeDisabled();
    await userEvent.type(input, "e");
    expect(confirm).toBeEnabled();
    await userEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("shows the failure and stays open", async () => {
    const onClose = vi.fn();
    render(
      <ConfirmDialog
        open
        onClose={onClose}
        onConfirm={() => Promise.reject(new Error("nope"))}
        title="Remove?"
        confirmLabel="Remove"
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Something went wrong/);
    expect(onClose).not.toHaveBeenCalled();
  });
});
