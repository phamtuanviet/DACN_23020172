"use client";

// Một luồng SSE /api/v1/events cho cả ứng dụng khi đã đăng nhập (docs mục 8.5, FR-CHK-03). Sự kiện
// chỉ là tín hiệu làm mới: ở đây chỉ invalidate query, dữ liệu đọc lại qua API thường nơi quyền xem
// vẫn được kiểm tra. Server đóng luồng khi access token hết hạn hay tài khoản bị khóa thì nối lại
// ngay (gặp 401 thì refresh rồi nối lại, refresh bị từ chối thì thôi); mất kết nối thì nối lại sau
// 1–30 giây. Mỗi lần nối lại tải lại một lần vì sự kiện lúc mất kết nối không được gửi bù. Trong
// lúc đó các trang vẫn tự tải lại định kỳ như trước.
import { EventStreamContentType, fetchEventSource } from "@microsoft/fetch-event-source";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { useAuthStore } from "@/shared/auth/auth-store";
import { refreshSession } from "@/shared/auth/session";
import { TEXT } from "@/shared/texts";
import { toast } from "@/shared/ui/toast";

const MAX_DELAY_MS = 30_000;

class Unauthorized extends Error {}

/** Sự kiện → các query cần tải lại. Trả true khi đã xử lý. */
export function applyClinicEvent(client: QueryClient, name: string): boolean {
  switch (name) {
    case "appointment.changed":
      void client.invalidateQueries({ queryKey: ["appointments"] });
      void client.invalidateQueries({ queryKey: ["doctor"] });
      void client.invalidateQueries({ queryKey: ["admin"] });
      return true;
    case "queue.changed":
      void client.invalidateQueries({ queryKey: ["appointments", "queue"] });
      void client.invalidateQueries({ queryKey: ["doctor"] });
      return true;
    case "offer.created":
      void client.invalidateQueries({ queryKey: ["waitlist"] });
      toast.success(TEXT.waitlist.offerToast);
      return true;
    default:
      return false;
  }
}

async function listen(client: QueryClient, signal: AbortSignal): Promise<void> {
  const token = useAuthStore.getState().accessToken;
  await fetchEventSource("/api/v1/events", {
    headers: {
      Accept: EventStreamContentType,
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    signal,
    openWhenHidden: true, // không đóng rồi mở lại luồng mỗi lần đổi tab
    async onopen(response) {
      const type = response.headers.get("content-type") ?? "";
      if (response.ok && type.startsWith(EventStreamContentType)) return;
      if (response.status === 401) throw new Unauthorized();
      throw new Error(`events ${response.status}`);
    },
    onmessage(message) {
      if (message.event) applyClinicEvent(client, message.event);
    },
    onerror(error) {
      throw error; // tự quản lý việc nối lại bên dưới
    },
  });
}

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      resolve();
    });
  });

export function ClinicEvents() {
  const status = useAuthStore((state) => state.status);
  const client = useQueryClient();

  useEffect(() => {
    if (status !== "authenticated") return;
    const controller = new AbortController();
    const { signal } = controller;
    async function run() {
      let delay = 1_000;
      let first = true;
      while (!signal.aborted) {
        try {
          if (!first) {
            void client.invalidateQueries({ queryKey: ["appointments"] });
            void client.invalidateQueries({ queryKey: ["waitlist"] });
          }
          first = false;
          await listen(client, signal);
          delay = 1_000; // server đóng luồng định kỳ: nối lại ngay
        } catch (error) {
          if (signal.aborted) return;
          if (error instanceof Unauthorized) {
            if (!(await refreshSession())) return;
            continue;
          }
          await sleep(delay, signal);
          delay = Math.min(delay * 2, MAX_DELAY_MS);
        }
      }
    }
    void run();
    return () => controller.abort();
  }, [status, client]);

  return null;
}
