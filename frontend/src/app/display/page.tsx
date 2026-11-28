import type { Metadata } from "next";
import { Suspense } from "react";

import { QueueDisplayPage } from "@/features/queue-display";

// Ngoài nhóm (public): toàn màn hình cho TV, không đầu trang, thanh tab (thiết kế mục 5).
export const metadata: Metadata = {
  title: "Màn hình chờ",
  robots: { index: false, follow: false },
};

export default function Page() {
  return (
    <Suspense>
      <QueueDisplayPage />
    </Suspense>
  );
}
