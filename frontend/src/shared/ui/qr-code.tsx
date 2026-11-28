// Mã QR vẽ bằng SVG từ bộ tạo trong shared/lib/qr.ts (không thêm thư viện). Luôn đen trên nền trắng
// kèm lề 4 ô theo tiêu chuẩn, kể cả ở giao diện tối, để máy quét đọc được.
import { useMemo } from "react";

import { cn } from "@/shared/lib/cn";
import { encodeQr } from "@/shared/lib/qr";

const QUIET_ZONE = 4;

export function QrCode({
  value,
  label,
  size = 192,
  className,
}: {
  value: string;
  label: string;
  size?: number;
  className?: string;
}) {
  const { path, extent } = useMemo(() => {
    const matrix = encodeQr(value);
    const commands = matrix.flatMap((row, y) =>
      row.map((dark, x) => (dark ? `M${x + QUIET_ZONE} ${y + QUIET_ZONE}h1v1h-1z` : "")),
    );
    return { path: commands.join(""), extent: matrix.length + QUIET_ZONE * 2 };
  }, [value]);
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${extent} ${extent}`}
      width={size}
      height={size}
      shapeRendering="crispEdges"
      className={cn("rounded-[8px]", className)}
    >
      <rect width={extent} height={extent} fill="#ffffff" />
      <path d={path} fill="#000000" />
    </svg>
  );
}
