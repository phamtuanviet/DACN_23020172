// Đọc liên kết trong email nhắc: /attendance#t=<token>&a=confirm|decline (docs mục 5.10). Token nằm
// sau dấu # nên trình duyệt không gửi lên server khi mở trang, không vào log hay Referer.

export type AttendanceAction = "confirm" | "decline";

export type AttendanceLink = { token: string | null; action: AttendanceAction | null };

const TOKEN = /^A1\.[A-Za-z0-9.]{8,97}$/;

export function readAttendanceLink(hash: string): AttendanceLink {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const token = params.get("t");
  const action = params.get("a");
  return {
    token: token && TOKEN.test(token) ? token : null,
    action: action === "confirm" || action === "decline" ? action : null,
  };
}
