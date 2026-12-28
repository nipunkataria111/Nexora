import { describe, expect, it } from "vitest";
import {
  formatDate,
  formatDateTime,
  formatDuration,
  formatInteger,
  formatMonthYear,
  getInitials,
} from "./formatters";

describe("formatters", () => {
  it("formats integers with thousands separators", () => {
    expect(formatInteger(8192)).toBe("8,192");
  });

  it("derives up to two initials", () => {
    expect(getInitials("Michael Lee")).toBe("ML");
    expect(getInitials("  ada  ")).toBe("A");
  });

  it("formats timestamps as in the design, with a dash for missing values", () => {
    expect(formatDateTime("2026-10-13T09:42:00")).toBe("Oct 13, 2026 · 09:42");
    expect(formatDateTime(null)).toBe("—");
    expect(formatDateTime("not a date")).toBe("—");
    expect(formatMonthYear("2026-10-01T00:00:00")).toBe("Oct 2026");
    expect(formatDate("2026-10-08T10:00:00")).toBe("Oct 08, 2026");
  });

  it("formats run durations with zero-padded seconds after the first minute", () => {
    expect(formatDuration(24)).toBe("24s");
    expect(formatDuration(108)).toBe("1m 48s");
    expect(formatDuration(182)).toBe("3m 02s");
    expect(formatDuration(-5)).toBe("0s");
  });
});
