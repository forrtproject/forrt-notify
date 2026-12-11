import { formatAge, formatDate, formatExpiry, formatRelative } from "./format";

const now = new Date(2026, 11, 12, 16, 0);

test("formatDate shows the date only", () => {
  expect(formatDate(new Date(2026, 11, 12, 14, 5).toISOString())).toBe("12 Dec 2026");
});

test("formatRelative picks minutes, hours or days", () => {
  const ago = (ms: number) => new Date(now.getTime() - ms).toISOString();
  expect(formatRelative(ago(10_000), now)).toBe("just now");
  expect(formatRelative(ago(5 * 60_000), now)).toBe("5 min ago");
  expect(formatRelative(ago(2 * 3600_000), now)).toBe("2 h ago");
  expect(formatRelative(ago(3 * 86400_000), now)).toBe("3 d ago");
  expect(formatRelative(null, now)).toBe("—");
});

test("formatExpiry counts whole days", () => {
  const at = (ms: number) => new Date(now.getTime() + ms).toISOString();
  expect(formatExpiry(at(2.5 * 86400_000), now)).toBe("Expires in 3 days");
  expect(formatExpiry(at(0.5 * 86400_000), now)).toBe("Expires in 1 day");
  expect(formatExpiry(at(-1000), now)).toBe("Expires today");
  expect(formatExpiry(null, now)).toBe("");
});

test("formatAge counts seconds, minutes, hours and days", () => {
  const ago = (ms: number) => new Date(now.getTime() - ms).toISOString();
  expect(formatAge(ago(0), now)).toBe("0 s ago");
  expect(formatAge(ago(42_000), now)).toBe("42 s ago");
  expect(formatAge(ago(5 * 60_000 + 9_000), now)).toBe("5 min ago");
  expect(formatAge(ago(2 * 3600_000), now)).toBe("2 h ago");
  expect(formatAge(ago(3 * 86400_000), now)).toBe("3 d ago");
  expect(formatAge(ago(-5000), now)).toBe("0 s ago");
  expect(formatAge(null, now)).toBe("—");
  expect(formatAge("nope", now)).toBe("—");
});
