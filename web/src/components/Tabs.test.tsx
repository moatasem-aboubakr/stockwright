import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { Tabs } from "./Tabs";

describe("Tabs", () => {
  it("follows the APG keyboard pattern", async () => {
    render(
      <Tabs
        label="Report sections"
        items={[
          { id: "a", label: "Accuracy", panel: <p>Accuracy panel</p> },
          { id: "b", label: "Calibration", panel: <p>Calibration panel</p> },
          { id: "c", label: "Decisions", panel: <p>Decisions panel</p> },
        ]}
      />,
    );
    const first = screen.getByRole("tab", { name: "Accuracy" });
    expect(first).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel", { name: "Accuracy" })).toHaveTextContent("Accuracy panel");
    expect(screen.getByRole("tab", { name: "Calibration" })).toHaveAttribute("tabindex", "-1");
    first.focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Calibration" })).toHaveFocus();
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Calibration panel");
    await userEvent.keyboard("{End}");
    expect(screen.getByRole("tab", { name: "Decisions" })).toHaveAttribute("aria-selected", "true");
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Accuracy" })).toHaveFocus();
    await userEvent.keyboard("{ArrowLeft}{Home}");
    expect(screen.getByRole("tab", { name: "Accuracy" })).toHaveAttribute("aria-selected", "true");
  });
});
