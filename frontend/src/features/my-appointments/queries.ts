"use client";

// Phần mở rộng P3 của Lịch của tôi: xác nhận sẽ đến (FR-ATT-02), mã check-in (FR-CHK-01) và thứ tự
// chờ trong ngày khám (FR-CHK-04). Key nằm dưới ["appointments"] để luồng sự kiện làm mới được.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api/client";
import { toApiError } from "@/shared/api/errors";
import type { Appointment, CheckinCode, QueuePlace } from "@/shared/api/types";

export function useConfirmAttendance() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (id: number): Promise<Appointment> => {
      const { data, error } = await api.POST("/api/v1/appointments/{appointment_id}/attendance", {
        params: { path: { appointment_id: id } },
      });
      if (!data) throw toApiError(error);
      return data;
    },
    onSettled: () => client.invalidateQueries({ queryKey: ["appointments"] }),
  });
}

/** Mã chỉ phụ thuộc lịch và ngày khám nên không cần tải lại khi chưa đổi giờ. */
export function useCheckinCode(id: number, enabled: boolean) {
  return useQuery({
    queryKey: ["appointments", "checkin-code", id],
    enabled,
    staleTime: 10 * 60_000,
    queryFn: async (): Promise<CheckinCode> => {
      const { data, error } = await api.GET("/api/v1/appointments/{appointment_id}/checkin-code", {
        params: { path: { appointment_id: id } },
      });
      if (!data) throw toApiError(error);
      return data;
    },
  });
}

/** Thứ tự chờ: sự kiện queue.changed làm mới ngay; tải lại mỗi 30 giây phòng khi mất luồng. */
export function useQueuePlace(id: number, enabled: boolean) {
  return useQuery({
    queryKey: ["appointments", "queue", id],
    enabled,
    refetchInterval: 30_000,
    queryFn: async (): Promise<QueuePlace> => {
      const { data, error } = await api.GET("/api/v1/appointments/{appointment_id}/queue", {
        params: { path: { appointment_id: id } },
      });
      if (!data) throw toApiError(error);
      return data;
    },
  });
}
