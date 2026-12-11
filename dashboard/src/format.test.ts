import { formatDate, formatDateTime } from "./format";

const now = new Date(2026, 11, 12, 16, 0);

test("formatDateTime shows only the time for today", () => {
  expect(formatDateTime(new Date(2026, 11, 12, 14, 5).toISOString(), now)).toBe("14:05");
});

test("formatDateTime adds the day and month for other days", () => {
  expect(formatDateTime(new Date(2026, 11, 10, 14, 5).toISOString(), now)).toBe("10 Dec 14:05");
});

test("formatDateTime handles missing and invalid values", () => {
  expect(formatDateTime(null, now)).toBe("—");
  expect(formatDateTime("nope", now)).toBe("—");
});

test("formatDate shows the date only", () => {
  expect(formatDate(new Date(2026, 11, 12, 14, 5).toISOString())).toBe("12 Dec 2026");
});
