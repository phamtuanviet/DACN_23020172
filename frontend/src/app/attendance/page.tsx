import type { Metadata } from "next";

import { AttendancePage } from "@/features/attendance";

// Ngoài nhóm (public): đầu trang gọn, không thanh tab, không chỉ mục tìm kiếm (thiết kế mục 5).
export const metadata: Metadata = {
  title: "Xác nhận lịch khám",
  robots: { index: false, follow: false },
  referrer: "no-referrer",
};

export default function Page() {
  return <AttendancePage />;
}
