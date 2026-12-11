import { fireEvent, render, screen } from "@testing-library/react";
import { makeScore } from "../scores";
import { VerdictCard } from "./VerdictCard";

const stages = {
  parse: makeScore(9, 11),
  enrich: makeScore(7, 8),
  check: makeScore(0, 0),
  gate: makeScore(1, 6),
};

function setup() {
  const onSelect = vi.fn();
  const onRuns = vi.fn();
  render(<VerdictCard total={11} stages={stages} runs={makeScore(3, 3)} onSelect={onSelect} onRuns={onRuns} />);
  return { onSelect, onRuns };
}

test("shows the total and one row per stage plus runs", () => {
  setup();
  expect(screen.getByText("11")).toBeInTheDocument();
  expect(screen.getAllByRole("button")).toHaveLength(5);
  expect(screen.getByRole("button", { name: "Parse: 82 out of 100, 9 of 11" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Runs: 100 out of 100, 3 of 3" })).toBeInTheDocument();
});

test("says so when a stage has no data", () => {
  setup();
  expect(screen.getByRole("button", { name: "Check: no data yet" })).toHaveTextContent("No data yet");
});

test("clicking Enrich selects the parsed bucket", () => {
  const { onSelect } = setup();
  fireEvent.click(screen.getByRole("button", { name: /^Enrich/ }));
  expect(onSelect).toHaveBeenCalledWith("parsed");
});

test("clicking Runs scrolls to runs", () => {
  const { onRuns } = setup();
  fireEvent.click(screen.getByRole("button", { name: /^Runs/ }));
  expect(onRuns).toHaveBeenCalled();
});
