// Chỉ dùng trong client component. Phần ngày khám trong chi tiết lịch (P3): nút "Tôi sẽ đến"
// (FR-ATT-02), mã QR check-in (FR-CHK-01) và thứ tự chờ sau khi check-in (FR-CHK-04).
import { useState } from "react";

import { errorMessage, toApiError } from "@/shared/api/errors";
import type { AppointmentDetail } from "@/shared/api/types";
import {
  clinicDay,
  formatDayLong,
  formatStamp,
  formatTime,
  todayInClinic,
} from "@/shared/lib/datetime";
import { TEXT } from "@/shared/texts";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { CheckIcon } from "@/shared/ui/icons";
import { QrCode } from "@/shared/ui/qr-code";
import { toast } from "@/shared/ui/toast";

import { useCheckinCode, useConfirmAttendance, useQueuePlace } from "./queries";

const A = TEXT.attendance;
const Q = TEXT.queue;

export function VisitPanel({ detail, upcoming }: { detail: AppointmentDetail; upcoming: boolean }) {
  const [today] = useState(todayInClinic);
  const examDay = clinicDay(detail.start_at);
  if (detail.status === "ARRIVED" && examDay === today) return <QueueCard id={detail.id} />;
  if (detail.status !== "BOOKED" || examDay < today) return null;
  return (
    <>
      {upcoming ? <AttendanceCard detail={detail} /> : null}
      <CheckinCard detail={detail} isToday={examDay === today} />
    </>
  );
}

function AttendanceCard({ detail }: { detail: AppointmentDetail }) {
  const confirm = useConfirmAttendance();
  if (detail.attendance_confirmed_at) {
    return (
      <p className="flex items-center gap-2 rounded-[10px] bg-completed-soft px-4 py-3 text-[15px] text-completed">
        <CheckIcon size={18} className="shrink-0" />
        {A.confirmedAt(formatStamp(detail.attendance_confirmed_at))}
      </p>
    );
  }
  return (
    <div className="flex flex-col items-start gap-2.5 rounded-[10px] border border-line px-4 py-3">
      <p className="font-semibold">{A.question}</p>
      <Button
        size="sm"
        loading={confirm.isPending}
        onClick={() =>
          confirm.mutate(detail.id, {
            onSuccess: () => toast.success(A.confirmedToast),
            onError: (error) => toast.error(errorMessage(toApiError(error))),
          })
        }
      >
        {A.willCome}
      </Button>
    </div>
  );
}

function CheckinCard({ detail, isToday }: { detail: AppointmentDetail; isToday: boolean }) {
  const query = useCheckinCode(detail.id, true);
  return (
    <div className="flex flex-col gap-2 border-t border-divider pt-4">
      <h2 className="font-semibold">{A.checkinTitle}</h2>
      <p className="text-sm text-muted">
        {isToday ? Q.notCheckedIn : `${Q.codeNote} (${formatDayLong(clinicDay(detail.start_at))})`}
      </p>
      {query.isPending ? (
        <span aria-hidden="true" className="size-44 animate-pulse rounded-[8px] bg-divider" />
      ) : query.isError ? (
        <Alert tone="danger">{errorMessage(toApiError(query.error))}</Alert>
      ) : (
        <QrCode
          value={query.data.code}
          label={A.checkinAlt(detail.code)}
          size={176}
          className="self-center border border-line"
        />
      )}
    </div>
  );
}

function QueueCard({ id }: { id: number }) {
  const query = useQueuePlace(id, true);
  if (query.isPending) {
    return <span aria-hidden="true" className="h-20 animate-pulse rounded-[10px] bg-divider" />;
  }
  if (query.isError) return <Alert tone="danger">{errorMessage(toApiError(query.error))}</Alert>;
  const place = query.data;
  return (
    <section
      aria-label={Q.title}
      aria-live="polite"
      className="flex flex-col gap-1 rounded-[10px] bg-primary-soft px-4 py-3 text-primary-ink"
    >
      <h2 className="text-sm font-semibold">{Q.title}</h2>
      {place.position === 0 ? (
        <p className="text-lg font-bold">{Q.inRoom}</p>
      ) : place.position !== null ? (
        <>
          <p className="text-lg font-bold">{Q.position(place.position, place.doctor.name)}</p>
          {place.estimated_start_at ? <p>{Q.eta(formatTime(place.estimated_start_at))}</p> : null}
        </>
      ) : null}
      <p className="text-sm">{Q.waiting(place.waiting)}</p>
    </section>
  );
}
