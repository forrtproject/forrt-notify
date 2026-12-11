import { fireEvent, render, screen } from "@testing-library/react";
import { Header } from "./components/Header";

afterEach(() => {
  document.documentElement.removeAttribute("data-theme");
  localStorage.clear();
});

test("the theme button flips data-theme and remembers the choice", () => {
  document.documentElement.setAttribute("data-theme", "light");
  render(<Header lease={null} updatedAt={null} />);
  fireEvent.click(screen.getByRole("button", { name: "Switch to dark mode" }));
  expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  expect(localStorage.getItem("theme")).toBe("dark");
  fireEvent.click(screen.getByRole("button", { name: "Switch to light mode" }));
  expect(document.documentElement).toHaveAttribute("data-theme", "light");
  expect(localStorage.getItem("theme")).toBe("light");
});
