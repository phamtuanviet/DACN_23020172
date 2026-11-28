"use client";

// Danh sách chờ của bệnh nhân (P3, UC21; docs mục 5.8, 9.4): lượt chờ đang hiệu lực kèm lời mời
// đang giữ. Đặt từ lời mời đi qua đúng luồng đặt lịch, nên làm mới cả lịch hẹn và khung trống.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api/client";
import { toApiError } from "@/shared/api/errors";
import type { Appointment, DayPart, WaitlistEntry, WaitlistMine } from "@/shared/api/types";
import { refreshAfterChange } from "@/shared/appointments/queries";

const KEY = ["waitlist", "me"] as const;

export function useMyWaitlist(enabled = true) {
  return useQuery({
    queryKey: KEY,
    enabled,
    // Lời mời giữ 15 phút: tự tải lại mỗi 30 giây phòng khi luồng sự kiện bị ngắt
    refetchInterval: 30_000,
    queryFn: async (): Promise<WaitlistMine> => {
      const { data, error } = await api.GET("/api/v1/waitlist/me");
      if (!data) throw toApiError(error);
      return data;
    },
  });
}

export type JoinInput = {
  serviceId: number;
  doctorId: number | null;
  dateFrom: string;
  dateTo: string;
  partOfDay: DayPart;
};

export function useJoinWaitlist() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (input: JoinInput): Promise<WaitlistEntry> => {
      const { data, error } = await api.POST("/api/v1/waitlist", {
        body: {
          service_id: input.serviceId,
          doctor_id: input.doctorId,
          date_from: input.dateFrom,
          date_to: input.dateTo,
          part_of_day: input.partOfDay,
        },
      });
      if (!data) throw toApiError(error);
      return data;
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ["waitlist"] }),
  });
}

export function useLeaveWaitlist() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (entryId: number): Promise<WaitlistEntry> => {
      const { data, error } = await api.POST("/api/v1/waitlist/{entry_id}/cancel", {
        params: { path: { entry_id: entryId } },
      });
      if (!data) throw toApiError(error);
      return data;
    },
    onSettled: () => client.invalidateQueries({ queryKey: ["waitlist"] }),
  });
}

export function useAcceptOffer() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number): Promise<Appointment> => {
      const { data, error } = await api.POST("/api/v1/waitlist/offers/{offer_id}/accept", {
        params: { path: { offer_id: offerId } },
        body: {},
      });
      if (!data) throw toApiError(error);
      return data;
    },
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: ["waitlist"] }),
        refreshAfterChange(client),
      ]),
  });
}

export function useDeclineOffer() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (offerId: number): Promise<WaitlistEntry> => {
      const { data, error } = await api.POST("/api/v1/waitlist/offers/{offer_id}/decline", {
        params: { path: { offer_id: offerId } },
      });
      if (!data) throw toApiError(error);
      return data;
    },
    onSettled: () => client.invalidateQueries({ queryKey: ["waitlist"] }),
  });
}
