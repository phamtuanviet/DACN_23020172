"use client";

// Màn hình chờ ở sảnh (P3, UC22; FR-CHK-03, 04; thiết kế mục 5): công khai, không đầu trang, thanh
// tab hay khung chat, dành cho TV đặt ngang. Mỗi bác sĩ có lịch hôm nay một cột: mã đang khám và
// các mã kế tiếp, chỉ 4 ký tự cuối của mã lịch (AC-24). Luồng SSE công khai báo hàng đợi đổi thì
// tải lại sau chưa tới nửa giây; mất luồng thì tự tải lại mỗi 10 giây. Không hiệu ứng nhấp nháy.
// ?doctor=1&doctor=2 chỉ hiện các bác sĩ đó (mỗi phòng một màn hình).
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { api } from "@/shared/api/client";
import { toApiError } from "@/shared/api/errors";
import type { QueueDisplay } from "@/shared/api/types";
import { formatDayFull, formatTime, todayInClinic } from "@/shared/lib/datetime";
import { CLINIC, TEXT } from "@/shared/texts";
import { LogoMark } from "@/shared/ui/logo";

const T = TEXT.display;
const POLL_LIVE_MS = 60_000;
const POLL_OFFLINE_MS = 10_000;
const DEBOUNCE_MS = 400; // gom các sự kiện liền nhau thành một lần tải
const MAX_RETRY_MS = 30_000;

export function QueueDisplayPage() {
  const searchParams = useSearchParams();
  const doctorIds = searchParams
    .getAll("doctor")
    .filter((value) => /^\d{1,9}$/.test(value))
    .map(Number)
    .slice(0, 20);
  const filter = doctorIds.join(",");
  const [live, setLive] = useState(false);
  const client = useQueryClient();

  const query = useQuery({
    queryKey: ["queue-display", filter],
    refetchInterval: live ? POLL_LIVE_MS : POLL_OFFLINE_MS,
    queryFn: async (): Promise<QueueDisplay> => {
      const ids = filter ? filter.split(",").map(Number) : undefined;
      const { data, error } = await api.GET("/api/v1/queue/display", {
        params: { query: { doctor_id: ids } },
      });
      if (!data) throw toApiError(error);
      return data;
    },
  });

  useEffect(() => {
    const wanted = new Set(filter ? filter.split(",").map(Number) : []);
    let source: EventSource | null = null;
    let retry: number | undefined;
    let pending: number | undefined;
    let delay = 1_000;
    let closed = false;

    const refresh = () => {
      window.clearTimeout(pending);
      pending = window.setTimeout(
        () => void client.invalidateQueries({ queryKey: ["queue-display"] }),
        DEBOUNCE_MS,
      );
    };

    function connect() {
      source = new EventSource("/api/v1/queue/display/events");
      source.addEventListener("ready", () => {
        delay = 1_000;
        setLive(true);
        refresh(); // sự kiện lúc mất kết nối không được gửi bù
      });
      source.addEventListener("queue.changed", (event) => {
        try {
          const { doctor_id: doctorId } = JSON.parse(event.data) as { doctor_id?: number };
          if (wanted.size > 0 && doctorId !== undefined && !wanted.has(doctorId)) return;
        } catch {
          // dữ liệu lạ: cứ tải lại cho chắc
        }
        refresh();
      });
      source.onerror = () => {
        source?.close();
        setLive(false);
        if (closed) return;
        retry = window.setTimeout(connect, delay);
        delay = Math.min(delay * 2, MAX_RETRY_MS);
      };
    }

    connect();
    return () => {
      closed = true;
      source?.close();
      window.clearTimeout(retry);
      window.clearTimeout(pending);
    };
  }, [client, filter]);

  const doctors = query.data?.doctors ?? [];

  return (
    <div className="flex min-h-screen flex-col bg-ink text-white">
      <header className="flex flex-wrap items-center justify-between gap-4 px-6 py-5 md:px-10">
        <div className="flex items-center gap-3">
          <LogoMark inverted size={44} />
          <span className="text-2xl font-bold md:text-3xl">{CLINIC.name}</span>
        </div>
        <Clock />
      </header>

      <main className="flex-1 px-6 pb-6 md:px-10">
        <h1 className="sr-only">{T.title}</h1>
        {query.isPending ? null : doctors.length === 0 ? (
          <p className="py-16 text-center text-3xl text-white/80">{T.noDoctors}</p>
        ) : (
          <ul className="grid gap-5 [grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr))] md:gap-6">
            {doctors.map((doctor) => (
              <li
                key={doctor.id}
                className="flex flex-col gap-5 rounded-[16px] bg-white/[0.06] p-5 ring-1 ring-white/15 md:p-7"
              >
                <h2 className="text-2xl leading-tight font-semibold md:text-3xl">{doctor.name}</h2>
                <div className="flex flex-col gap-1">
                  <p className="text-lg font-semibold tracking-wide text-[#7fd8cf] uppercase">
                    {T.inRoom}
                  </p>
                  <p className="font-mono text-6xl font-bold tracking-[0.08em] md:text-7xl">
                    {doctor.in_room ?? T.none}
                  </p>
                </div>
                <div className="flex flex-col gap-2">
                  <p className="text-lg font-semibold tracking-wide text-white/70 uppercase">
                    {T.next}
                  </p>
                  {doctor.next.length > 0 ? (
                    <ol className="flex flex-wrap gap-x-7 gap-y-2">
                      {doctor.next.map((code, index) => (
                        <li
                          key={`${code}-${index}`}
                          className="font-mono text-5xl font-bold tracking-[0.08em]"
                        >
                          {code}
                        </li>
                      ))}
                    </ol>
                  ) : (
                    <p className="text-5xl text-white/50">{T.none}</p>
                  )}
                </div>
                <p className="mt-auto text-xl text-white/80">
                  {TEXT.queue.waiting(doctor.waiting)}
                </p>
              </li>
            ))}
          </ul>
        )}
      </main>

      <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-white/15 px-6 py-4 text-xl text-white/80 md:px-10">
        <span>{T.note}</span>
        <span>{query.data ? T.updated(formatTime(query.data.generated_at)) : null}</span>
      </footer>
    </div>
  );
}

/** Giờ hiện tại, đổi mỗi 15 giây (đủ cho phút, không gây chuyển động liên tục). */
function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <div className="flex flex-col items-end">
      {/* Giờ lúc render trên server có thể lệch một phút so với trình duyệt */}
      <span suppressHydrationWarning className="text-4xl font-bold tabular-nums md:text-5xl">
        {formatTime(now)}
      </span>
      <span suppressHydrationWarning className="text-lg text-white/70">
        {formatDayFull(todayInClinic())}
      </span>
    </div>
  );
}
