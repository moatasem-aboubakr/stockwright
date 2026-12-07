import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type SubmitEvent } from "react";
import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import { ErrorSummary } from "../components/ErrorSummary";
import { Checkbox, Fieldset, TextField } from "../components/Field";
import { FormError } from "../components/FormError";
import { collectErrorSummary, useFormErrors } from "./forms";

type Name = "name" | "email" | "scopes";

function validation(errors: Record<string, string>): ApiError {
  return new ApiError({
    status: 422,
    code: "validation_error",
    message: "The request is invalid.",
    details: {
      errors: Object.entries(errors).map(([field, msg]) => ({ loc: ["body", field], msg })),
    },
  });
}

/** A form with two text fields and a checkbox group; `hideEmail` leaves the e-mail field off screen. */
function TestForm({
  error,
  withSummary = true,
  hideEmail = false,
}: {
  error: () => unknown;
  withSummary?: boolean;
  hideEmail?: boolean;
}) {
  const { formRef, fieldErrors, formError, summary, showApiError } = useFormErrors<Name>();
  const [count, setCount] = useState(0);
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setCount(count + 1);
    showApiError(error());
  }
  return (
    <form ref={formRef} onSubmit={submit} noValidate>
      {withSummary && <ErrorSummary items={summary} />}
      <TextField label="Organisation name" optional error={fieldErrors.name} />
      {!hideEmail && <TextField label="Billing e-mail" error={fieldErrors.email} />}
      <Fieldset legend="Scopes" error={fieldErrors.scopes}>
        <Checkbox label="Read" />
        <Checkbox label="Write" />
      </Fieldset>
      <FormError error={formError} />
      <button type="submit">Save</button>
    </form>
  );
}

describe("form error summary", () => {
  it("lists every flagged field in page order, linking to those on screen", async () => {
    render(
      <TestForm
        hideEmail
        error={() =>
          validation({
            scopes: "Choose at least one scope",
            email: "Value is not a valid e-mail address",
            name: "String should have at most 80 characters",
          })
        }
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const summary = await screen.findByRole("group", { name: "There are 3 problems" });
    await waitFor(() => expect(summary).toHaveFocus());
    const items = within(summary)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(items).toEqual([
      // "(optional)" in the label is not part of the field's name.
      "Organisation name: String should have at most 80 characters.",
      "Scopes: Choose at least one scope.",
      "Email: Value is not a valid e-mail address.",
    ]);
    expect(within(summary).getAllByRole("link")).toHaveLength(2);
    // Inline errors stay next to the fields.
    expect(screen.getByLabelText(/Organisation name/)).toHaveAttribute("aria-invalid", "true");
    await userEvent.click(within(summary).getByRole("link", { name: /^Scopes/ }));
    expect(screen.getByLabelText("Read")).toHaveFocus();
  });

  it("focuses the field itself when it is the only problem", async () => {
    render(<TestForm error={() => validation({ email: "Value is not a valid e-mail address" })} />);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByLabelText("Billing e-mail")).toHaveFocus());
    expect(screen.queryByRole("group", { name: /problem/ })).not.toBeInTheDocument();
  });

  it("matches an API message to its inline error despite stray whitespace", async () => {
    // The inline error is read back from the page (whitespace collapsed and trimmed); the flagged
    // message must still pair with it rather than be listed again as a field that isn't shown.
    render(
      <TestForm error={() => validation({ email: "Value is not a valid\n e-mail address " })} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByLabelText("Billing e-mail")).toHaveFocus());
    expect(screen.queryByRole("group", { name: /problem/ })).not.toBeInTheDocument();
  });

  it("focuses the first option of a group when the group is the only problem", async () => {
    render(<TestForm error={() => validation({ scopes: "Choose at least one scope" })} />);
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByLabelText("Read")).toHaveFocus());
    expect(screen.queryByRole("group", { name: /problem/ })).not.toBeInTheDocument();
  });

  it("falls back to the form-level error when a form has no summary", async () => {
    render(
      <TestForm
        withSummary={false}
        hideEmail
        error={() => validation({ email: "Value is not a valid e-mail address" })}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const message = await screen.findByText(
      "The request is invalid. Email: Value is not a valid e-mail address.",
    );
    await waitFor(() => expect(message.closest("[data-form-error]")).toHaveFocus());
  });

  it("in the fallback, keeps inline errors and focuses the form-level message", async () => {
    render(
      <TestForm
        withSummary={false}
        hideEmail
        error={() =>
          validation({
            name: "String should have at most 80 characters",
            email: "Value is not a valid e-mail address",
          })
        }
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const message = await screen.findByText(/^The request is invalid\. Name: .* Email: /);
    await waitFor(() => expect(message.closest("[data-form-error]")).toHaveFocus());
    expect(screen.getByLabelText(/Organisation name/)).toHaveAttribute("aria-invalid", "true");
  });

  it("shows errors that are not about a field at form level", async () => {
    render(
      <TestForm
        error={() => new ApiError({ status: 409, code: "conflict", message: "Name taken." })}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const message = await screen.findByText("Name taken.");
    await waitFor(() => expect(message.closest("[data-form-error]")).toHaveFocus());
    expect(screen.queryByRole("group", { name: /problem/ })).not.toBeInTheDocument();
  });

  it("pairs identical messages with distinct fields", () => {
    document.body.innerHTML = `
      <form>
        <label for="a">First</label><input id="a" aria-describedby="a-error" />
        <p class="sw-field__error" id="a-error">Field required.</p>
        <label for="b">Second</label><input id="b" aria-describedby="b-error" />
        <p class="sw-field__error" id="b-error">Field required.</p>
      </form>`;
    const form = document.querySelector("form")!;
    expect(
      collectErrorSummary(form, [
        ["first", "Field required."],
        ["second", "Field required."],
        ["token", "Field required."],
      ]),
    ).toEqual([
      { label: "First", message: "Field required.", targetId: "a" },
      { label: "Second", message: "Field required.", targetId: "b" },
      { label: "Token", message: "Field required.", targetId: null },
    ]);
    document.body.innerHTML = "";
  });
});
