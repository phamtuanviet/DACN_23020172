import type { Metadata } from "next";

import { AdminCheckinPage } from "@/features/admin";

export const metadata: Metadata = { title: "Tiếp đón" };

export default function Page() {
  return <AdminCheckinPage />;
}
