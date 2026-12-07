import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Checkbox, Fieldset, SelectField, TextField } from "./Field";

describe("fields", () => {
  it("links label, description and error to the input", () => {
    render(<TextField label="E-mail" description="We never share it." error="Enter an address." />);
    const input = screen.getByLabelText("E-mail");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("We never share it. Enter an address.");
  });

  it("has no invalid state or description without them", () => {
    render(<TextField label="Name" />);
    const input = screen.getByLabelText("Name");
    expect(input).not.toHaveAttribute("aria-invalid");
    expect(input).not.toHaveAttribute("aria-describedby");
  });

  it("renders select options", () => {
    render(
      <SelectField
        label="Role"
        value="admin"
        onChange={() => undefined}
        options={[
          { value: "admin", label: "Admin" },
          { value: "viewer", label: "Viewer" },
        ]}
      />,
    );
    expect(screen.getByLabelText("Role")).toHaveValue("admin");
    expect(screen.getAllByRole("option")).toHaveLength(2);
  });

  it("describes checkboxes and groups them with a legend", () => {
    render(
      <Fieldset legend="Scopes" error="Choose one.">
        <Checkbox label="Read" description="Read data." />
      </Fieldset>,
    );
    expect(screen.getByRole("group", { name: "Scopes" })).toHaveAccessibleDescription(
      "Choose one.",
    );
    expect(screen.getByRole("checkbox", { name: "Read" })).toHaveAccessibleDescription(
      "Read data.",
    );
  });
});
