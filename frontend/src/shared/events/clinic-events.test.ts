import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";

import { applyClinicEvent } from "./clinic-events";

function invalidated(name: string) {
  const client = new QueryClient();
  const spy = vi.spyOn(client, "invalidateQueries").mockResolvedValue();
  const handled = applyClinicEvent(client, name);
  return { handled, keys: spy.mock.calls.map(([filters]) => filters?.queryKey) };
}

describe("applyClinicEvent", () => {
  it("lịch đổi trạng thái: làm mới lịch hẹn, lịch bác sĩ, danh sách quản trị", () => {
    const { handled, keys } = invalidated("appointment.changed");
    expect(handled).toBe(true);
    expect(keys).toEqual([["appointments"], ["doctor"], ["admin"]]);
  });

  it("hàng đợi đổi: làm mới thứ tự chờ và lịch bác sĩ", () => {
    expect(invalidated("queue.changed").keys).toEqual([["appointments", "queue"], ["doctor"]]);
  });

  it("có lời mời giữ chỗ: làm mới danh sách chờ", () => {
    expect(invalidated("offer.created").keys).toEqual([["waitlist"]]);
  });

  it("sự kiện lạ hoặc ready thì bỏ qua", () => {
    expect(invalidated("ready")).toEqual({ handled: false, keys: [] });
  });
});
