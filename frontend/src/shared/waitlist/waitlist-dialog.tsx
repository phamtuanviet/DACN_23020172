// Chỉ dùng trong client component. Hộp thoại đăng ký chờ (P3, UC21 bước 2; thiết kế P-waitlist):
// mở từ ngày đã kín ở bước chọn giờ hoặc hồ sơ bác sĩ. Điều kiện vẫn còn khung thì backend trả
// WAITLIST_NOT_NEEDED kèm khung để đặt ngay thay vì chờ (FR-WL-01).
import Link from "next/link";
import { useState } from "react";

import { errorMessage, toApiError } from "@/shared/api/errors";
import type { DayPart } from "@/shared/api/types";
import { bookingHref } from "@/shared/availability/booking-href";
import { cn } from "@/shared/lib/cn";
import { addDays, formatDayFull, formatDayLong } from "@/shared/lib/datetime";
import { TEXT } from "@/shared/texts";
import { Alert } from "@/shared/ui/alert";
import { Button, buttonClass } from "@/shared/ui/button";
import { Dialog } from "@/shared/ui/dialog";
import { toast } from "@/shared/ui/toast";

import { useJoinWaitlist } from "./queries";

const T = TEXT.waitlist;
const SPANS = [1, 3, 7, 14]; // số ngày chờ, tối đa 14 (FR-WL-01)
const PARTS: DayPart[] = ["MORNING", "AFTERNOON", "EVENING", "ANY"];

export function WaitlistDialog({
  serviceId,
  serviceName,
  doctorId,
  doctorName,
  date,
  lastDay,
  onClose,
}: {
  serviceId: number;
  serviceName: string;
  doctorId: number | null;
  doctorName?: string;
  /** Ngày đã kín người dùng đang xem (YYYY-MM-DD) */
  date: string;
  /** Ngày cuối của cửa sổ đặt trước 30 ngày */
  lastDay: string;
  onClose: () => void;
}) {
  const [span, setSpan] = useState(1);
  const [part, setPart] = useState<DayPart>("ANY");
  const join = useJoinWaitlist();
  const error = join.error ? toApiError(join.error) : null;
  const dateTo = (() => {
    const end = addDays(date, span - 1);
    return end > lastDay ? lastDay : end;
  })();

  function submit() {
    join.mutate(
      { serviceId, doctorId, dateFrom: date, dateTo, partOfDay: part },
      {
        onSuccess: () => {
          toast.success(T.joined);
          onClose();
        },
      },
    );
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={T.dialogTitle}
      description={T.dialogIntro}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            {T.later}
          </Button>
          <Button onClick={submit} loading={join.isPending}>
            {join.isPending ? T.submitting : T.submit}
          </Button>
        </>
      }
    >
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-2 text-[15px]">
        <dt className="text-muted">{T.service}</dt>
        <dd className="font-medium">{serviceName}</dd>
        <dt className="text-muted">{T.doctor}</dt>
        <dd className="font-medium">{doctorName ?? T.anyDoctor}</dd>
        <dt className="text-muted">{T.from}</dt>
        <dd className="font-medium">{formatDayFull(date)}</dd>
      </dl>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-2 text-sm font-semibold">{T.to}</legend>
        <div className="flex flex-wrap gap-2">
          {SPANS.map((value) => (
            <ChoiceButton key={value} selected={span === value} onClick={() => setSpan(value)}>
              {T.days(value)}
            </ChoiceButton>
          ))}
        </div>
        {span > 1 ? <span className="text-sm text-muted">{formatDayLong(dateTo)}</span> : null}
      </fieldset>

      <fieldset className="flex flex-col gap-2">
        <legend className="mb-2 text-sm font-semibold">{T.part}</legend>
        <div className="flex flex-wrap gap-2">
          {PARTS.map((value) => (
            <ChoiceButton key={value} selected={part === value} onClick={() => setPart(value)}>
              {T.parts[value]}
            </ChoiceButton>
          ))}
        </div>
      </fieldset>

      {error?.code === "WAITLIST_NOT_NEEDED" ? (
        <div className="flex flex-col gap-2">
          <Alert tone="info">{T.notNeeded}</Alert>
          <ul className="flex flex-col gap-2">
            {(error.details?.slots ?? []).map((slot) => (
              <li
                key={`${slot.doctor_id}-${slot.start_at}`}
                className="flex items-center justify-between gap-3 rounded-control border border-line px-3 py-2"
              >
                <span className="text-sm">
                  <b>{slot.label}</b> · {slot.doctor_name}
                </span>
                <Link
                  href={bookingHref({
                    service: serviceId,
                    doctor: slot.doctor_id,
                    date: slot.start_at.slice(0, 10),
                    start: slot.start_at,
                  })}
                  className={buttonClass({ size: "sm", variant: "outline" })}
                >
                  {T.bookThis}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ) : error ? (
        <Alert tone="danger">{errorMessage(error)}</Alert>
      ) : null}
    </Dialog>
  );
}

function ChoiceButton({
  selected,
  onClick,
  children,
}: {
  selected: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onClick}
      className={cn(
        "h-10 rounded-control border px-4 text-[15px] font-semibold",
        selected
          ? "border-primary bg-primary-soft text-primary-ink"
          : "border-line text-ink hover:border-primary",
      )}
    >
      {children}
    </button>
  );
}
