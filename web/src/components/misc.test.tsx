import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { CopyField } from "./CopyField";
import { MenuButton } from "./MenuButton";
import { Meter } from "./Meter";
import { Pagination } from "./Pagination";
import { qrPath, QrCode } from "./QrCode";
import { Stat, StatGrid } from "./Stat";

describe("CopyField", () => {
  it("copies and announces the result", async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
    render(<CopyField label="API key" value="sw_abc_secret" />);
    expect(screen.getByLabelText("API key")).toHaveValue("sw_abc_secret");
    await user.click(screen.getByRole("button", { name: "Copy API key" }));
    expect(writeText).toHaveBeenCalledWith("sw_abc_secret");
    expect(screen.getByRole("status")).toHaveTextContent("Copied");
  });

  it("selects the value when the clipboard is unavailable", async () => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    render(<CopyField label="Secret" value="xyz" />);
    await user.click(screen.getByRole("button", { name: "Copy Secret" }));
    expect(screen.getByRole("status")).toHaveTextContent(/selected/);
  });
});

describe("Meter", () => {
  it("exposes value and limit as text and ARIA", () => {
    render(<Meter label="SKUs" value={450} max={500} unit="SKUs" />);
    const meter = screen.getByRole("meter", { name: "SKUs" });
    expect(meter).toHaveAttribute("aria-valuenow", "450");
    expect(meter).toHaveAttribute("aria-valuemax", "500");
    expect(meter).toHaveAttribute("aria-valuetext", "450 of 500 SKUs");
    expect(meter.closest(".sw-meter")).toHaveClass("sw-meter--warning");
  });

  it("flags usage at the limit", () => {
    render(<Meter label="API keys" value={1} max={1} />);
    expect(screen.getByRole("meter").closest(".sw-meter")).toHaveClass("sw-meter--danger");
  });
});

describe("Pagination", () => {
  it("disables unavailable directions and summarises the range", async () => {
    const onNext = vi.fn();
    render(
      <Pagination
        hasPrevious={false}
        hasNext
        onPrevious={() => undefined}
        onNext={onNext}
        range={{ from: 1, to: 50, total: 1234 }}
      />,
    );
    expect(screen.getByRole("navigation", { name: "Pagination" })).toHaveTextContent(
      "1–50 of 1,234",
    );
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(onNext).toHaveBeenCalledOnce();
  });
});

describe("MenuButton", () => {
  it("discloses its panel and closes on Escape, returning focus", async () => {
    render(
      <MenuButton label="Account" buttonContent="Sam">
        {(close) => (
          <a href="#x" onClick={close}>
            Security
          </a>
        )}
      </MenuButton>,
    );
    const button = screen.getByRole("button", { name: "Account" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    screen.getByRole("link", { name: "Security" }).focus();
    await userEvent.keyboard("{Escape}");
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveFocus();
  });
});

describe("Stat", () => {
  it("renders a description list", () => {
    render(
      <StatGrid>
        <Stat label="Fill rate" value="95.1%" detail="90% interval 93–97%" />
      </StatGrid>,
    );
    expect(screen.getByRole("term")).toHaveTextContent("Fill rate");
    expect(screen.getAllByRole("definition")[0]).toHaveTextContent("95.1%");
  });
});

describe("QrCode", () => {
  it("draws the code locally as SVG with an accessible name", () => {
    const value =
      "otpauth://totp/Stockwright:sam%40example.test?secret=JBSWY3DPEHPK3PXP&issuer=Stockwright";
    const first = qrPath(value);
    expect(first.path.length).toBeGreaterThan(100);
    expect(qrPath(value)).toEqual(first);
    expect(first.size).toBeGreaterThan(21 + 8 - 1);
    render(<QrCode value={value} label="QR code" />);
    const svg = screen.getByRole("img", { name: "QR code" });
    expect(svg.tagName.toLowerCase()).toBe("svg");
    expect(document.querySelector("img")).toBeNull();
  });
});
