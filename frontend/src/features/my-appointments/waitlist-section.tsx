// Chỉ dùng trong client component. Mục Đang chờ chỗ của Lịch của tôi (P3, UC21; FR-WL-01..03):
// lượt chờ đang hiệu lực và lời mời giữ khung kèm đồng hồ đếm ngược; đặt bằng một lần bấm.
// Mutation nằm ở WaitlistSection (luôn còn trên trang): làm mới danh sách xong thì thẻ của lượt chờ
// vừa đặt hoặc vừa hủy biến mất, callback đặt trên thẻ sẽ không bao giờ chạy.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { errorMessage, toApiError } from "@/shared/api/errors";
import type { Appointment, WaitlistEntry, WaitlistOffer } from "@/shared/api/types";
import { cn } from "@/shared/lib/cn";
import { formatCountdown, msLeft } from "@/shared/lib/countdown";
import { clinicDay, formatDayFull, formatTime, formatTimeRange } from "@/shared/lib/datetime";
import { TEXT } from "@/shared/texts";
import { Alert } from "@/shared/ui/alert";
import { Button } from "@/shared/ui/button";
import { BellIcon, ClockIcon } from "@/shared/ui/icons";
import { toast } from "@/shared/ui/toast";
import { describeSpan } from "@/shared/waitlist/describe";
import {
  useAcceptOffer,
  useDeclineOffer,
  useLeaveWaitlist,
  useMyWaitlist,
} from "@/shared/waitlist/queries";

const T = TEXT.waitlist;

const showError = (error: unknown) => toast.error(errorMessage(toApiError(error)));

type OfferActions = {
  /** id lời mời đang được đặt, đang được bỏ qua; null khi không có */
  accepting: number | null;
  declining: number | null;
  accept: (offer: WaitlistOffer) => void;
  decline: (offer: WaitlistOffer) => void;
};

export function WaitlistSection({ onBooked }: { onBooked: (appointment: Appointment) => void }) {
  const query = useMyWaitlist();
  const accept = useAcceptOffer();
  const decline = useDeclineOffer();
  const leave = useLeaveWaitlist();

  const actions: OfferActions = {
    accepting: accept.isPending ? (accept.variables ?? null) : null,
    declining: decline.isPending ? (decline.variables ?? null) : null,
    accept: (offer) =>
      accept.mutate(offer.id, {
        onSuccess: (appointment) => {
          toast.success(T.accepted(appointment.code));
          onBooked(appointment);
        },
        onError: showError,
      }),
    decline: (offer) =>
      decline.mutate(offer.id, { onSuccess: () => toast.success(T.declined), onError: showError }),
  };

  if (query.isError) return <Alert tone="danger">{T.loadError}</Alert>;
  const items = query.data?.items ?? [];
  if (!query.data || items.length === 0) return null;
  return (
    <section aria-labelledby="dang-cho-cho" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3">
        <h2 id="dang-cho-cho" className="text-lg font-semibold">
          {T.sectionTitle}
        </h2>
        <span className="text-sm text-muted">
          {T.sectionCount(items.length, query.data.max_active)}
        </span>
      </div>
      <ul className="flex flex-col gap-3">
        {items.map((entry) => (
          <EntryCard
            key={entry.id}
            entry={entry}
            actions={actions}
            leaving={leave.isPending && leave.variables === entry.id}
            onLeave={() =>
              leave.mutate(entry.id, { onSuccess: () => toast.success(T.left), onError: showError })
            }
          />
        ))}
      </ul>
    </section>
  );
}

function EntryCard({
  entry,
  actions,
  leaving,
  onLeave,
}: {
  entry: WaitlistEntry;
  actions: OfferActions;
  leaving: boolean;
  onLeave: () => void;
}) {
  return (
    <li
      className={cn(
        "flex flex-col gap-3 rounded-card bg-surface p-3.5 sm:p-4",
        entry.offer ? "border-[1.5px] border-primary" : "border border-line",
      )}
    >
      {entry.offer ? <OfferBlock offer={entry.offer} actions={actions} /> : null}
      <div className="flex items-start gap-3">
        <span
          aria-hidden="true"
          className="flex size-9 shrink-0 items-center justify-center rounded-full bg-primary-soft text-primary"
        >
          <BellIcon size={18} />
        </span>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="font-semibold">{entry.service.name}</span>
          <span className="text-sm text-muted">
            {entry.doctor?.name ?? T.anyDoctor} · {describeSpan(entry)}
          </span>
          {entry.offer ? null : <span className="text-sm text-muted">{T.waitingNote}</span>}
        </span>
        <Button variant="ghost" size="sm" loading={leaving} onClick={onLeave}>
          {T.leave}
        </Button>
      </div>
    </li>
  );
}

/** Mili giây còn lại tới `deadline`, cập nhật mỗi giây. */
function useRemaining(deadline: string): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return msLeft(deadline, now);
}

function OfferBlock({ offer, actions }: { offer: WaitlistOffer; actions: OfferActions }) {
  const client = useQueryClient();
  const remaining = useRemaining(offer.expires_at);
  const expired = remaining <= 0;
  const accepting = actions.accepting === offer.id;
  const busy = accepting || actions.declining === offer.id;

  useEffect(() => {
    // Hết giờ giữ: tải lại để lời mời biến mất (khung đã chuyển cho người kế tiếp)
    if (expired) void client.invalidateQueries({ queryKey: ["waitlist"] });
  }, [expired, client]);

  return (
    <div className="flex flex-col gap-2 rounded-[10px] bg-primary-soft px-4 py-3 text-primary-ink">
      <p className="text-sm font-semibold">{T.offerTitle}</p>
      <p className="text-lg leading-6 font-bold">
        {formatDayFull(clinicDay(offer.start_at))} ·{" "}
        <span className="tabular-nums">{formatTimeRange(offer.start_at, offer.end_at)}</span>
      </p>
      <p className="text-sm">{offer.doctor.name}</p>
      <p className="flex flex-wrap items-center gap-x-1.5 text-sm">
        <ClockIcon size={16} className="shrink-0" />
        {expired ? (
          T.offerExpired
        ) : (
          <>
            {T.offerHold(formatTime(offer.expires_at))}
            <span aria-hidden="true" className="font-semibold tabular-nums">
              · {T.offerCountdown(formatCountdown(remaining))}
            </span>
          </>
        )}
      </p>
      <div className="flex gap-2">
        <Button
          size="sm"
          disabled={expired || busy}
          loading={accepting}
          onClick={() => actions.accept(offer)}
        >
          {T.accept}
        </Button>
        <Button
          variant="secondary"
          size="sm"
          disabled={expired || busy}
          loading={actions.declining === offer.id}
          onClick={() => actions.decline(offer)}
        >
          {T.decline}
        </Button>
      </div>
    </div>
  );
}
