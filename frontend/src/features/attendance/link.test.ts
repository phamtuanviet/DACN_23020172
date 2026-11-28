import { describe, expect, it } from "vitest";

import { readAttendanceLink } from "./link";

const TOKEN = "A1.4120.1792040400.Q6Q2ZJ5W3ZK7MVYQ5B2ZPJXJ6E";

describe("readAttendanceLink", () => {
  it("đọc token và hành động trong phần sau dấu #", () => {
    expect(readAttendanceLink(`#t=${TOKEN}&a=decline`)).toEqual({
      token: TOKEN,
      action: "decline",
    });
  });

  it("thiếu hành động vẫn mở được trang, chỉ không chọn sẵn nút nào", () => {
    expect(readAttendanceLink(`#t=${TOKEN}`)).toEqual({ token: TOKEN, action: null });
  });

  it("bỏ qua token sai dạng (mã check-in, ký tự lạ) và hành động lạ", () => {
    expect(readAttendanceLink("#t=C1.7.20261027.ABC&a=delete")).toEqual({
      token: null,
      action: null,
    });
    expect(readAttendanceLink("#t=A1.1.2.<script>").token).toBeNull();
    expect(readAttendanceLink("").token).toBeNull();
  });
});
