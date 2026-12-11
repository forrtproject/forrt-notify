import { fireEvent, render, screen } from "@testing-library/react";
import { Funnel } from "./Funnel";

const counts = { ingested: 5, parsed: 3, enriched: 0, checked: 0, gated: 0, notified: 0, delivery_failed: 2 };

test("shows counts and selects a bucket", () => {
  const onSelect = vi.fn();
  render(<Funnel counts={counts} selected={null} onSelect={onSelect} />);
  expect(screen.getByRole("button", { name: /Ingested/ })).toHaveTextContent("5");
  const parsed = screen.getByRole("button", { name: /Parsed/ });
  expect(parsed).toHaveTextContent("3");
  fireEvent.click(parsed);
  expect(onSelect).toHaveBeenCalledWith("parsed");
});

test("lists off-path statuses and marks the selected one", () => {
  render(<Funnel counts={counts} selected="delivery_failed" onSelect={() => {}} />);
  const failed = screen.getByRole("button", { name: /Delivery failed/ });
  expect(failed).toHaveTextContent("Delivery failed 2");
  expect(failed).toHaveAttribute("aria-pressed", "true");
});
