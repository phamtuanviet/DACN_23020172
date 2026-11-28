"use client";

// Trang xác nhận tham dự mở từ email nhắc (P3, UC23; FR-ATT-01, 02), không cần đăng nhập. Mở trang
// chỉ đọc (BR-13): bộ quét thư mở trước cũng không ghi gì. Chỉ khi bấm nút mới ghi: "Tôi sẽ đến" ghi
// xác nhận một lần, "Không đến được" hủy lịch theo mốc 2 giờ (BR-08). Trang không có họ tên, lý do
// khám vì email có thể bị chuyển tiếp. Đầu trang gọn, một cột, nút lớn (thiết kế mục 5).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState, useSyncExternalStore } from "react";

import { api } from "@/shared/api/client";
import { errorMessage, toApiError } from "@/shared/api/errors";
import type { AttendanceView } from "@/shared/api/types";
import { loginHref } from "@/shared/auth/navigation";
import {
  clinicDay,
  formatDayFull,
  formatDayLong,
  formatStamp,
  formatTime,
  formatTimeRange,
} from "@/shared/lib/datetime";
import { CLINIC, TEXT } from "@/shared/texts";
import { Alert } from "@/shared/ui/alert";
import { StatusBadge } from "@/shared/ui/badge";
import { Button, buttonClass } from "@/shared/ui/button";
import { CheckIcon } from "@/shared/ui/icons";
import { Logo } from "@/shared/ui/logo";
import { QrCode } from "@/shared/ui/qr-code";

import { readAttendanceLink, type AttendanceAction } from "./link";

const T = TEXT.attendance;
const MY_APPOINTMENTS = "/me/appointments";

// Token đọc rồi xóa khỏi thanh địa chỉ để không nằm lại trong lịch sử trình duyệt; tải lại trang thì
// mở lại liên kết từ email. Mở liên kết khác trong cùng tab (chỉ đổi phần #) thì đọc liên kết mới.
let captured = "";

function captureHash(): string {
  if (window.location.hash) captured = window.location.hash;
  return captured;
}

function subscribe(onChange: () => void) {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
}

export function AttendancePage() {
  // Phần sau dấu # chỉ có ở trình duyệt: lúc render trên server coi như đang tải.
  const hash = useSyncExternalStore(subscribe, captureHash, () => null);
  const link = hash === null ? null : readAttendanceLink(hash);

  useEffect(() => {
    if (!window.location.hash) return;
    const { pathname, search } = window.location;
    window.history.replaceState(window.history.state, "", `${pathname}${search}`);
  }, [hash]);

  return (
    <div className="flex min-h-screen flex-col bg-ground">
      <header className="border-b border-line bg-surface">
        <div className="mx-auto flex h-16 max-w-[560px] items-center px-4">
          <Logo />
        </div>
      </header>
      <main className="mx-auto flex w-full max-w-[560px] flex-col gap-5 px-4 py-6">
        <h1 className="text-2xl leading-8 font-semibold">{T.title}</h1>
        {link === null ? (
          <Loading />
        ) : link.token ? (
          <TokenView key={hash} token={link.token} initialAction={link.action} />
        ) : (
          <Invalid message={T.noToken} />
        )}
      </main>
    </div>
  );
}

function Loading() {
  return (
    <div aria-busy="true" aria-label={T.loading} className="flex flex-col gap-3">
      <span className="h-28 animate-pulse rounded-card bg-divider" />
      <span className="h-14 animate-pulse rounded-control bg-divider" />
    </div>
  );
}

function Invalid({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-start gap-4 rounded-card border border-line bg-surface p-5">
      <Alert tone="warning" title={T.invalidTitle}>
        {message}
      </Alert>
      <Link href={loginHref(MY_APPOINTMENTS)} className={buttonClass({ size: "lg", block: true })}>
        {T.login}
      </Link>
    </div>
  );
}

function useAttendance(token: string) {
  const client = useQueryClient();
  const key = ["attendance", token];
  const view = useQuery({
    queryKey: key,
    retry: false,
    refetchOnWindowFocus: false,
    queryFn: async (): Promise<AttendanceView> => {
      const { data, error } = await api.POST("/api/v1/attendance/view", { body: { token } });
      if (!data) throw toApiError(error);
      return data;
    },
  });
  const confirm = useMutation({
    mutationFn: async (): Promise<AttendanceView> => {
      const { data, error } = await api.POST("/api/v1/attendance/confirm", { body: { token } });
      if (!data) throw toApiError(error);
      return data;
    },
    onSuccess: (data) => client.setQueryData(key, data),
  });
  const decline = useMutation({
    mutationFn: async (): Promise<AttendanceView> => {
      const { data, error } = await api.POST("/api/v1/attendance/decline", { body: { token } });
      if (!data) throw toApiError(error);
      return data;
    },
    onSuccess: (data) => client.setQueryData(key, data),
  });
  return { view, confirm, decline };
}

function TokenView({
  token,
  initialAction,
}: {
  token: string;
  initialAction: AttendanceAction | null;
}) {
  const { view, confirm, decline } = useAttendance(token);
  const [asking, setAsking] = useState(initialAction === "decline");

  if (view.isPending) return <Loading />;
  if (view.isError) {
    const error = toApiError(view.error);
    if (error.code === "LINK_INVALID") return <Invalid message={T.invalidBody} />;
    return (
      <div className="flex flex-col items-start gap-3">
        <Alert tone="danger">{errorMessage(error)}</Alert>
        <Button variant="secondary" onClick={() => void view.refetch()}>
          {TEXT.common.retry}
        </Button>
      </div>
    );
  }

  const data = view.data;
  const actionError = confirm.error ?? decline.error;
  const phone = data.clinic_phone || CLINIC.phone;

  return (
    <>
      <Summary view={data} />

      {data.status === "CANCELLED" ? (
        <div className="flex flex-col items-start gap-3 rounded-card border border-line bg-surface p-5">
          <h2 className="text-lg font-semibold">{T.cancelledTitle}</h2>
          <p className="text-muted">{T.cancelledBody}</p>
          <Link href="/booking" className={buttonClass({ size: "lg", block: true })}>
            {TEXT.appointments.newBooking}
          </Link>
        </div>
      ) : data.status !== "BOOKED" ? (
        <Alert tone="info">{T.statusNote(TEXT.appointments.statuses[data.status])}</Alert>
      ) : (
        <section aria-label={T.question} className="flex flex-col gap-3">
          {data.attendance_confirmed_at ? (
            <p className="flex items-center gap-2 rounded-[10px] bg-completed-soft px-4 py-3 text-completed">
              <CheckIcon size={20} className="shrink-0" />
              {T.confirmedAt(formatStamp(data.attendance_confirmed_at))}
            </p>
          ) : (
            <>
              <h2 className="text-lg font-semibold">{T.question}</h2>
              <Button
                size="lg"
                block
                loading={confirm.isPending}
                disabled={decline.isPending}
                onClick={() => confirm.mutate()}
              >
                {T.willCome}
              </Button>
            </>
          )}

          {asking ? (
            <div className="flex flex-col gap-3 rounded-card border border-danger-line bg-surface p-4">
              {data.can_cancel ? (
                <>
                  <p className="font-semibold">{T.declineAsk}</p>
                  {data.change_until ? (
                    <p className="text-sm text-muted">
                      {T.declineNote(
                        `${formatTime(data.change_until)} ${formatDayLong(clinicDay(data.change_until))}`,
                      )}
                    </p>
                  ) : null}
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <Button
                      variant="danger"
                      size="lg"
                      loading={decline.isPending}
                      disabled={confirm.isPending}
                      onClick={() => decline.mutate()}
                    >
                      {T.declineYes}
                    </Button>
                    <Button variant="secondary" size="lg" onClick={() => setAsking(false)}>
                      {T.declineNo}
                    </Button>
                  </div>
                </>
              ) : (
                <Alert tone="warning">{T.declineLocked(phone)}</Alert>
              )}
            </div>
          ) : (
            <Button variant="secondary" size="lg" block onClick={() => setAsking(true)}>
              {T.cannotCome}
            </Button>
          )}

          {actionError ? (
            <Alert tone="danger">{errorMessage(toApiError(actionError))}</Alert>
          ) : null}
        </section>
      )}

      {data.checkin_code ? (
        <section className="flex flex-col items-center gap-3 rounded-card border border-line bg-surface p-5 text-center">
          <h2 className="text-lg font-semibold">{T.checkinTitle}</h2>
          <QrCode value={data.checkin_code} label={T.checkinAlt(data.code)} size={208} />
          <p className="text-sm text-muted">{T.checkinBody}</p>
        </section>
      ) : null}

      <Link href={loginHref(MY_APPOINTMENTS)} className="self-center font-semibold text-primary">
        {TEXT.appointments.title}
      </Link>
    </>
  );
}

function Summary({ view }: { view: AttendanceView }) {
  return (
    <div className="flex flex-col gap-3 rounded-card border border-line bg-surface p-5">
      <div className="flex items-center justify-between gap-3">
        <span className="font-mono text-lg font-bold tracking-wide">{view.code}</span>
        <StatusBadge status={view.status} />
      </div>
      <div className="flex flex-col rounded-[10px] bg-primary-soft px-4 py-3 text-primary-ink">
        <span className="font-semibold">{formatDayFull(clinicDay(view.start_at))}</span>
        <span className="text-xl font-bold tabular-nums">
          {formatTimeRange(view.start_at, view.end_at)}
        </span>
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1.5 text-[15px]">
        <dt className="text-muted">{TEXT.booking.summaryService}</dt>
        <dd className="font-medium">{view.service.name}</dd>
        <dt className="text-muted">{TEXT.booking.summaryDoctor}</dt>
        <dd className="font-medium">{view.doctor.name}</dd>
      </dl>
    </div>
  );
}
