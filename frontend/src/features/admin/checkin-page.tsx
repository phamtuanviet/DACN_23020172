"use client";

// Tiếp đón (P3, UC22; FR-CHK-02; thiết kế mục 5): quét QR bằng camera hoặc gõ mã lịch, đối chiếu
// tóm tắt rồi mới bấm Xác nhận đã đến (Đã đặt → Đã đến qua API chuyển trạng thái có sẵn). Máy
// tính: camera bên trái, tóm tắt bên phải; điện thoại: xếp dọc. Danh sách đang chờ tự làm mới qua
// luồng sự kiện.
import { useRef, useState, type SyntheticEvent } from "react";

import { errorMessage, toApiError } from "@/shared/api/errors";
import type { CheckinLookup } from "@/shared/api/types";
import { cn } from "@/shared/lib/cn";
import { formatTime, formatTimeRange, todayInClinic } from "@/shared/lib/datetime";
import { TEXT } from "@/shared/texts";
import { Alert } from "@/shared/ui/alert";
import { StatusBadge } from "@/shared/ui/badge";
import { Button, buttonClass } from "@/shared/ui/button";
import { inputClass } from "@/shared/ui/field";
import { CheckIcon, QrIcon, ScreenIcon } from "@/shared/ui/icons";
import { toast } from "@/shared/ui/toast";

import { useAdminAppointments, useChangeStatus, useCheckinLookup } from "./queries";
import { useQrScanner } from "./use-qr-scanner";

const T = TEXT.checkin;

export function AdminCheckinPage() {
  const lookup = useCheckinLookup();
  const change = useChangeStatus();
  const [manual, setManual] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const {
    videoRef,
    state: camera,
    start,
    stop,
  } = useQrScanner((code) => {
    if (!lookup.isPending) lookup.mutate(code);
  });

  function submit(event: SyntheticEvent<HTMLFormElement>) {
    event.preventDefault();
    const code = manual.trim();
    if (code) lookup.mutate(code);
  }

  function arrive(result: CheckinLookup) {
    change.mutate(
      { id: result.appointment_id, status: "ARRIVED" },
      {
        onSuccess: () => {
          toast.success(T.arrived(result.code));
          lookup.mutate(result.code); // đọc lại để thấy giờ check-in
          setManual("");
          input.current?.focus(); // sẵn sàng cho lần quét kế tiếp
        },
        onError: (error) => toast.error(errorMessage(toApiError(error))),
      },
    );
  }

  const scanning = camera === "scanning" || camera === "starting";

  return (
    <main className="mx-auto flex w-full max-w-[1280px] flex-col gap-4 px-4 py-6 md:px-7">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-col gap-1">
          <h1 className="text-2xl font-semibold md:text-[26px] md:leading-[34px]">{T.title}</h1>
          <p className="text-muted">{T.subtitle}</p>
        </div>
        <a
          href="/display"
          target="_blank"
          rel="noopener"
          className={buttonClass({ variant: "secondary", size: "sm" })}
        >
          <ScreenIcon size={18} />
          {T.openDisplay}
        </a>
      </div>

      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-2">
        <section className="flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface p-4 md:p-5">
          <div className="relative aspect-[4/3] overflow-hidden rounded-[10px] bg-ink">
            <video
              ref={videoRef}
              muted
              playsInline
              aria-label={T.cameraLabel}
              className={cn("size-full object-cover", !scanning && "invisible")}
            />
            {scanning ? (
              <span
                aria-hidden="true"
                className="absolute inset-[18%] rounded-[12px] border-2 border-white/80"
              />
            ) : (
              <span className="absolute inset-0 flex items-center justify-center text-white/70">
                <QrIcon size={56} />
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {scanning ? (
              <Button variant="secondary" onClick={stop}>
                {T.stopCamera}
              </Button>
            ) : (
              <Button onClick={() => void start()}>{T.startCamera}</Button>
            )}
            <span className="text-sm text-muted" aria-live="polite">
              {camera === "scanning" ? T.scanning : null}
            </span>
          </div>
          {camera === "unsupported" ? (
            <Alert tone="warning">{T.cameraUnsupported}</Alert>
          ) : camera === "denied" ? (
            <Alert tone="warning">{T.cameraDenied}</Alert>
          ) : null}

          <form onSubmit={submit} className="flex flex-col gap-2 border-t border-divider pt-4">
            <label htmlFor="ma-tiep-don" className="text-sm font-semibold">
              {T.manualLabel}
            </label>
            <span id="ma-tiep-don-goi-y" className="text-sm text-muted">
              {T.manualHint}
            </span>
            <div className="flex gap-2">
              <input
                ref={input}
                id="ma-tiep-don"
                aria-describedby="ma-tiep-don-goi-y"
                // Máy quét cầm tay gõ mã như bàn phím rồi Enter: ô phải sẵn con trỏ khi mở trang
                autoFocus
                value={manual}
                onChange={(event) => setManual(event.target.value)}
                placeholder={T.manualPlaceholder}
                autoComplete="off"
                autoCapitalize="characters"
                spellCheck={false}
                maxLength={80}
                className={cn(inputClass(), "font-mono uppercase")}
              />
              <Button type="submit" loading={lookup.isPending} disabled={!manual.trim()}>
                {T.lookup}
              </Button>
            </div>
          </form>
        </section>

        <section
          aria-live="polite"
          className="flex min-w-0 flex-col gap-4 rounded-card border border-line bg-surface p-4 md:p-5"
        >
          {lookup.isError ? (
            <Alert tone="danger">{errorMessage(toApiError(lookup.error))}</Alert>
          ) : lookup.data ? (
            <LookupResult
              result={lookup.data}
              arriving={change.isPending}
              onArrive={() => arrive(lookup.data)}
            />
          ) : (
            <p className="py-10 text-center text-muted">{T.resultEmpty}</p>
          )}
        </section>
      </div>

      <WaitingToday />
    </main>
  );
}

function LookupResult({
  result,
  arriving,
  onArrive,
}: {
  result: CheckinLookup;
  arriving: boolean;
  onArrive: () => void;
}) {
  const rows: [string, string][] = [
    [T.patient, result.patient_name],
    [T.time, formatTimeRange(result.start_at, result.end_at)],
    [T.doctor, result.doctor.name],
    [T.service, result.service.name],
  ];
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <span className="font-mono text-xl font-bold tracking-wide">{result.code}</span>
        <StatusBadge status={result.status} />
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-2 text-[15px]">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="min-w-0 font-medium break-words">{value}</dd>
          </div>
        ))}
      </dl>
      <p
        className={cn(
          "flex items-center gap-2 text-sm",
          result.attendance_confirmed_at ? "text-completed" : "text-muted",
        )}
      >
        {result.attendance_confirmed_at ? <CheckIcon size={16} /> : null}
        {result.attendance_confirmed_at ? T.confirmed : T.notConfirmed}
      </p>
      {result.status === "BOOKED" ? (
        <Button size="lg" block loading={arriving} onClick={onArrive}>
          {T.arrive}
        </Button>
      ) : result.status === "ARRIVED" && result.checked_in_at ? (
        <Alert tone="info">{T.alreadyArrived(formatTime(result.checked_in_at))}</Alert>
      ) : (
        <Alert tone="warning">{T.statusOther(TEXT.appointments.statuses[result.status])}</Alert>
      )}
    </>
  );
}

function WaitingToday() {
  const [today] = useState(todayInClinic);
  const query = useAdminAppointments({
    dateFrom: today,
    dateTo: today,
    status: "ARRIVED",
    page: 1,
    pageSize: 50,
  });
  const items = query.data?.items ?? [];
  return (
    <section className="flex flex-col gap-3 rounded-card border border-line bg-surface p-4 md:p-5">
      <h2 className="text-lg font-semibold">
        {T.todayTitle}
        {query.data ? <span className="font-normal text-muted"> · {query.data.total}</span> : null}
      </h2>
      {query.isError ? (
        <Alert tone="danger">{TEXT.admin.loadError}</Alert>
      ) : items.length === 0 ? (
        <p className="text-sm text-muted">{query.isPending ? TEXT.common.loading : T.todayEmpty}</p>
      ) : (
        <ul className="grid grid-cols-1 gap-2 md:grid-cols-2 xl:grid-cols-3">
          {items.map((item) => (
            <li
              key={item.id}
              className="flex items-center gap-3 rounded-[10px] border border-line px-3 py-2.5"
            >
              <span className="font-mono text-sm font-bold">{item.code.slice(-4)}</span>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate font-medium">{item.patient.name}</span>
                <span className="truncate text-sm text-muted">
                  {formatTime(item.start_at)} · {item.doctor.name}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
