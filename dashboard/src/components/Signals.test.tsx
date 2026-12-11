import { fireEvent, render, screen } from "@testing-library/react";
import { Signals, type Signal } from "./Signals";

const failed: Signal = {
  key: "failed",
  label: "Failed deliveries",
  value: 2,
  tone: "bad",
  hint: "Delivery errors",
  status: "delivery_failed",
};
const waiting: Signal = { key: "waiting", label: "Ingested waiting", value: 0, tone: "none", hint: "To parse" };

test("shows the verdict word and the count for a tile", () => {
  render(<Signals signals={[failed, waiting]} selected={null} onSelect={() => {}} />);
  const tile = screen.getByRole("button", { name: /Failed deliveries/ });
  expect(tile).toHaveTextContent("Problem");
  expect(tile).toHaveTextContent("2");
  expect(screen.getByText("Ingested waiting").closest(".signal")).toHaveTextContent("No data");
});

test("only tiles with a status are buttons and they select it", () => {
  const onSelect = vi.fn();
  render(<Signals signals={[failed, waiting]} selected={null} onSelect={onSelect} />);
  expect(screen.getAllByRole("button")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button"));
  expect(onSelect).toHaveBeenCalledWith("delivery_failed");
});
