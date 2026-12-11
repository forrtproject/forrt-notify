import { fireEvent, render, screen } from "@testing-library/react";
import { DocumentList } from "./DocumentList";

afterEach(() => vi.restoreAllMocks());

const doc = {
  source_id: "a",
  title: "A Paper",
  provider: "osf",
  status: "parsed",
  doi: "10.1/x",
  published_at: "2026-12-01",
};

test("lists documents and closes", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ documents: [doc] }) }));
  const onClose = vi.fn();
  render(<DocumentList status="parsed" onClose={onClose} />);
  expect(await screen.findByText("A Paper")).toBeInTheDocument();
  expect(screen.getByText("10.1/x")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(onClose).toHaveBeenCalled();
});

test("shows an error when loading fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("down")));
  render(<DocumentList status="parsed" onClose={() => {}} />);
  expect(await screen.findByText("Couldn't load documents.")).toBeInTheDocument();
});

test("says so when empty", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({ documents: [] }) }));
  render(<DocumentList status="parsed" onClose={() => {}} />);
  expect(await screen.findByText("No documents with this status.")).toBeInTheDocument();
});
