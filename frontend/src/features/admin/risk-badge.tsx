// Nhãn nguy cơ vắng mặt (P3, FR-ATT-03, 04; BR-14), chỉ quản trị thấy. Thiết kế mục 5: luôn có
// chữ Thấp, Vừa, Cao, không chỉ dựa vào màu; lý do hiện khi rê chuột hoặc focus vào nhãn (bảng),
// hoặc in ngay dưới nhãn (thẻ trên điện thoại, không có rê chuột).
import { useEffect, useState } from "react";

import type { AdminAppointment, NoShowRisk, RiskLevel } from "@/shared/api/types";
import { cn } from "@/shared/lib/cn";
import { TEXT } from "@/shared/texts";
import { CheckIcon } from "@/shared/ui/icons";

const R = TEXT.risk;

const TONES: Record<RiskLevel, string> = {
  LOW: "bg-completed-soft text-completed",
  MEDIUM: "bg-amber-soft text-amber-ink",
  HIGH: "bg-noshow-soft text-noshow",
};

const TIP_WIDTH = 256;

export function RiskBadge({ risk }: { risk: NoShowRisk }) {
  const reasons = risk.reasons.join("; ");
  // Bảng cuộn ngang (overflow) sẽ cắt chú thích định vị tuyệt đối: dùng vị trí cố định theo nhãn.
  const [tip, setTip] = useState<{ top: number; left: number } | null>(null);

  useEffect(() => {
    if (!tip) return;
    const hide = () => setTip(null);
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
    };
  }, [tip]);

  function show(target: HTMLElement) {
    const rect = target.getBoundingClientRect();
    const left = Math.min(Math.max(8, rect.left), window.innerWidth - TIP_WIDTH - 8);
    setTip({ top: rect.bottom + 6, left });
  }

  return (
    <>
      <button
        type="button"
        aria-label={R.label(R.levels[risk.level], reasons)}
        onMouseEnter={(event) => show(event.currentTarget)}
        onMouseLeave={() => setTip(null)}
        onFocus={(event) => show(event.currentTarget)}
        onBlur={() => setTip(null)}
        className={cn(
          "h-6 rounded-full px-2.5 text-xs font-semibold whitespace-nowrap",
          TONES[risk.level],
        )}
      >
        {R.levels[risk.level]}
      </button>
      {tip ? (
        <span
          aria-hidden="true"
          style={{ top: tip.top, left: tip.left, width: TIP_WIDTH }}
          className="pointer-events-none fixed z-50 rounded-[8px] bg-ink px-3 py-2 text-xs leading-5 font-normal text-white shadow-lg"
        >
          {reasons}
        </span>
      ) : null}
    </>
  );
}

/** Thẻ trên điện thoại: nhãn kèm lý do in sẵn. */
export function RiskLine({ risk }: { risk: NoShowRisk }) {
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
      <span className={cn("rounded-full px-2.5 py-0.5 text-xs font-semibold", TONES[risk.level])}>
        {R.column}: {R.levels[risk.level]}
      </span>
      <span className="text-muted">{risk.reasons.join("; ")}</span>
    </span>
  );
}

/** Cột Xác nhận: chỉ có nghĩa với lịch Đã đặt. */
export function ConfirmCell({ item }: { item: AdminAppointment }) {
  if (item.status !== "BOOKED") return <span className="text-muted">—</span>;
  return item.attendance_confirmed_at ? (
    <span className="inline-flex items-center gap-1 font-semibold text-completed">
      <CheckIcon size={14} />
      {R.confirmed}
    </span>
  ) : (
    <span className="text-muted">{R.notConfirmed}</span>
  );
}
