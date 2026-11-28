import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AvailabilityDay } from "@/shared/api/types";

import { MonthCalendar } from "./month-calendar";

afterEach(cleanup);

const slot = {
  start_at: "2026-10-30T08:00:00+07:00",
  end_at: "2026-10-30T08:20:00+07:00",
  doctors: [{ id: 3, name: "ThS. BS. Trần Minh" }],
};

function days(): Map<string, AvailabilityDay> {
  const list: AvailabilityDay[] = [
    { date: "2026-10-29", status: "OFF", slots: [] },
    { date: "2026-10-30", status: "OPEN", slots: [slot] },
    { date: "2026-10-31", status: "FULL", slots: [] },
  ];
  return new Map(list.map((day) => [day.date, day]));
}

function renderCalendar() {
  const onSelect = vi.fn();
  render(
    <MonthCalendar
      month="2026-10"
      days={days()}
      today="2026-10-27"
      selected="2026-10-30"
      loading={false}
      canPrev={false}
      canNext
      onPrev={() => {}}
      onNext={() => {}}
      onSelect={onSelect}
    />,
  );
  return onSelect;
}

const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;

describe("MonthCalendar", () => {
  it("ngày còn khung ghi số khung, chọn được", () => {
    const onSelect = renderCalendar();
    const open = button("Thứ Sáu, 30/10/2026, 1 khung");
    expect(open.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(open);
    expect(onSelect).toHaveBeenCalledWith("2026-10-30");
  });

  it("ngày hết khung vẫn bấm được để đăng ký chờ, không nhầm với ngày còn khung", () => {
    const onSelect = renderCalendar();
    const full = button("Thứ Bảy, 31/10/2026, hết khung");
    expect(full.disabled).toBe(false);
    // e2e chọn ngày còn khung bằng nhãn kết thúc bằng "<số> khung"
    expect(full.getAttribute("aria-label")).not.toMatch(/\d+ khung$/);
    fireEvent.click(full);
    expect(onSelect).toHaveBeenCalledWith("2026-10-31");
  });

  it("ngày nghỉ và ngày ngoài khoảng đặt không bấm được", () => {
    renderCalendar();
    expect(button("29, nghỉ").disabled).toBe(true);
    expect(button("26").disabled).toBe(true);
  });
});
