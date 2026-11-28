"use client";

// Quét mã QR bằng camera qua BarcodeDetector có sẵn của trình duyệt, không thêm thư viện (TD-35).
// Trình duyệt chưa có API này (Firefox, Chrome trên Windows, Linux) thì trang Tiếp đón chỉ còn ô
// gõ mã (dùng được với máy quét cầm tay).
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";

type Detected = { rawValue: string };
type Detector = { detect(source: HTMLVideoElement): Promise<Detected[]> };
type DetectorClass = {
  new (options: { formats: string[] }): Detector;
  getSupportedFormats?: () => Promise<string[]>;
};

export type ScannerState = "idle" | "starting" | "scanning" | "unsupported" | "denied";

const SCAN_EVERY_MS = 250;
// Mã vẫn nằm trước camera thì không tra lại; rời khung quá 4 giây rồi quay lại mới tính là lần mới.
const REPEAT_AFTER_MS = 4_000;

function detectorClass(): DetectorClass | undefined {
  return (globalThis as { BarcodeDetector?: DetectorClass }).BarcodeDetector;
}

async function supportsQr(Detector: DetectorClass): Promise<boolean> {
  if (!Detector.getSupportedFormats) return true;
  try {
    return (await Detector.getSupportedFormats()).includes("qr_code");
  } catch {
    return false;
  }
}

export function useQrScanner(onCode: (code: string) => void): {
  videoRef: RefObject<HTMLVideoElement | null>;
  state: ScannerState;
  start: () => Promise<void>;
  stop: () => void;
} {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<number | null>(null);
  const lastRef = useRef<{ code: string; at: number } | null>(null);
  // Mỗi lần bật hay tắt tăng số lượt: lần bật đang chờ quyền camera mà thấy số đã đổi (đã tắt,
  // đã rời trang) thì tự trả camera, không để đèn camera sáng mãi.
  const runRef = useRef(0);
  const onCodeRef = useRef(onCode);
  const [state, setState] = useState<ScannerState>("idle");

  useEffect(() => {
    onCodeRef.current = onCode;
  });

  const release = useCallback(() => {
    runRef.current += 1;
    if (timerRef.current !== null) window.clearInterval(timerRef.current);
    timerRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
  }, []);

  const stop = useCallback(() => {
    release();
    setState("idle");
  }, [release]);

  const start = useCallback(async () => {
    release();
    const run = runRef.current;
    const current = () => run === runRef.current;
    const Detector = detectorClass();
    if (!Detector || !navigator.mediaDevices?.getUserMedia || !(await supportsQr(Detector))) {
      if (current()) setState("unsupported");
      return;
    }
    if (!current()) return;
    setState("starting");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment" },
        audio: false,
      });
    } catch {
      if (current()) setState("denied");
      return;
    }
    const video = videoRef.current;
    if (!current() || !video) {
      stream.getTracks().forEach((track) => track.stop());
      if (current()) setState("idle");
      return;
    }
    streamRef.current = stream;
    video.srcObject = stream;
    try {
      await video.play();
    } catch {
      if (current()) stop();
      return;
    }
    if (!current()) return;
    const detector = new Detector({ formats: ["qr_code"] });
    let busy = false;
    timerRef.current = window.setInterval(() => {
      if (busy || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) return;
      busy = true;
      detector
        .detect(video)
        .then(([first]) => {
          const code = first?.rawValue.trim();
          if (!code || !current()) return;
          const now = Date.now();
          const last = lastRef.current;
          lastRef.current = { code, at: now };
          if (last?.code === code && now - last.at < REPEAT_AFTER_MS) return;
          onCodeRef.current(code);
        })
        .catch(() => {}) // khung hình lỗi: thử khung sau
        .finally(() => {
          busy = false;
        });
    }, SCAN_EVERY_MS);
    setState("scanning");
  }, [release, stop]);

  useEffect(() => release, [release]); // rời trang thì tắt camera

  return { videoRef, state, start, stop };
}
