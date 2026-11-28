import { describe, expect, it } from "vitest";

import { describeSpan } from "./describe";

describe("describeSpan", () => {
  it("khoảng nhiều ngày ghi buổi rồi ngày đầu, ngày cuối", () => {
    expect(
      describeSpan({ part_of_day: "MORNING", date_from: "2026-10-17", date_to: "2026-10-30" }),
    ).toBe("Sáng, Thứ Bảy 17/10 – Thứ Sáu 30/10");
  });

  it("chờ một ngày, cả ngày", () => {
    expect(
      describeSpan({ part_of_day: "ANY", date_from: "2026-10-31", date_to: "2026-10-31" }),
    ).toBe("Cả ngày, Thứ Bảy 31/10");
  });
});
