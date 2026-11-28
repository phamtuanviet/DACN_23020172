// Chữ mô tả lượt chờ (P3, UC21). Thuần, không gọi API, để test được.
import type { WaitlistEntry } from "@/shared/api/types";
import { formatDayLong } from "@/shared/lib/datetime";
import { TEXT } from "@/shared/texts";

const T = TEXT.waitlist;

/** "Sáng, Thứ Bảy 17/10 – Thứ Sáu 30/10"; chờ một ngày thì chỉ "Sáng, Thứ Bảy 17/10". */
export function describeSpan(
  entry: Pick<WaitlistEntry, "part_of_day" | "date_from" | "date_to">,
): string {
  const range =
    entry.date_from === entry.date_to
      ? formatDayLong(entry.date_from)
      : `${formatDayLong(entry.date_from)} – ${formatDayLong(entry.date_to)}`;
  return T.entry(T.parts[entry.part_of_day], range);
}
