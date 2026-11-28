import { expect, test, type Page } from "@playwright/test";

// Phần mở rộng P3, các trang công khai không cần đăng nhập (không tốn lượt của giới hạn đăng nhập
// 10 lần/phút/IP): màn hình chờ ở sảnh (FR-CHK-04, AC-24) và trang xác nhận tham dự mở từ email
// (FR-ATT-01, AC-25). Luồng có đăng nhập (xác nhận tham dự, mã check-in, màn hình chờ đổi ngay khi
// bác sĩ bấm Đã đến) nằm trong test bác sĩ của staff.spec.ts.

async function noHorizontalScroll(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

test("màn hình chờ chỉ có mã rút gọn, không đầu trang, không khung chat", async ({ page }) => {
  await page.goto("/display");
  await expect(page.getByText("Theo dõi 4 ký tự cuối mã lịch hẹn của bạn.")).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Điều hướng chính" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Hỏi trợ lý" })).toHaveCount(0);
  // AC-24: không email, số điện thoại, mã lịch đầy đủ (chỉ 4 ký tự cuối)
  const text = await page.locator("main").innerText();
  expect(text).not.toMatch(/@|\b0\d{9}\b|LH-\d{6}-/);
  await noHorizontalScroll(page);
});

test("liên kết xác nhận thiếu hoặc bị sửa thì báo rõ, không ghi gì", async ({ page }) => {
  await page.goto("/attendance");
  await expect(page.getByText("Liên kết thiếu mã xác nhận.", { exact: false })).toBeVisible();

  const forged = "A1.1.1793776200.AAAAAAAAAAAAAAAAAAAAAAAAAA";
  await page.goto(`/attendance#t=${forged}&a=confirm`);
  await expect(page.getByText("Liên kết không còn hiệu lực")).toBeVisible();
  await expect(page.getByRole("link", { name: "Đăng nhập" })).toBeVisible();
  // Token đã đọc thì xóa khỏi thanh địa chỉ, không nằm lại trong lịch sử trình duyệt
  await expect(page).toHaveURL(/\/attendance$/);
  await noHorizontalScroll(page);
});
