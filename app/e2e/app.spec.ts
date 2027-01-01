import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { expect, test } from "./harness";

/** Plain resizing, so the tests need no model download. */
const plain = { upscale: { model: "bicubic", tile: 64 } };

test("starts with Stable Diffusion selected and asks for its download", async ({ page, desk }) => {
  const [photo] = await desk.pictures(["photo.png", 200, 150]);
  await desk.launch();
  await expect(page.getByRole("heading", { name: "Drop images or a folder here" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "Best" })).toBeChecked();
  await desk.drop([photo]);
  await expect(page.getByText("Stable Diffusion x4 needs a one-time download")).toBeVisible();
  await expect(page.getByRole("button", { name: "Upscale 1 image" })).toBeDisabled();
});

test("upscales a batch, reports the broken file, then compares", async ({ page, desk }) => {
  const [a, b] = await desk.pictures(["a.png", 300, 200], ["b.png", 130, 90]);
  desk.saveSettings(plain);
  await desk.launch();
  desk.chosen = [a, b];
  await page.getByRole("button", { name: "Add images" }).first().click();
  const list = page.getByRole("complementary", { name: "Images" });
  await expect(list.getByRole("listitem")).toHaveCount(2);

  writeFileSync(b, readFileSync(b).subarray(0, 300)); // breaks after it was added
  await page.getByRole("button", { name: "Upscale 2 images" }).click();
  await expect(list.getByText("1200 × 800")).toBeVisible();
  await expect(list.getByText("b.png is damaged")).toBeVisible();
  expect(existsSync(desk.path("Upscaled/a_x4.png"))).toBe(true);

  await list.getByRole("button", { name: /^a\.png/ }).click();
  const divider = page.getByRole("slider", { name: "Compare before and after" });
  await expect(divider).toHaveAttribute("aria-valuenow", "50");
  await divider.focus();
  await page.keyboard.press("ArrowRight");
  await expect(divider).toHaveAttribute("aria-valuenow", "55");
  await page.getByRole("button", { name: "Show in folder" }).click();
  await expect.poll(() => desk.opened).toEqual([desk.path("Upscaled/a_x4.png")]);
});

test("tries an area without touching the files", async ({ page, desk }) => {
  const [photo] = await desk.pictures(["photo.png", 900, 600]);
  desk.saveSettings(plain);
  await desk.launch();
  await desk.drop([photo]);
  await page.getByRole("button", { name: "Try on an area" }).click();
  await page.getByRole("group", { name: /photo.png/ }).click();
  await expect(page.getByRole("slider", { name: /Compare/ })).toBeVisible();
  expect(existsSync(desk.path("Upscaled"))).toBe(false);
  await page.getByText("2×").click(); // the trial no longer matches the settings
  await expect(page.getByRole("slider", { name: /Compare/ })).toBeHidden();
});

test("pauses, resumes and cancels", async ({ page, desk }) => {
  const photos = await desk.pictures(
    ...Array.from({ length: 30 }, (_, i) => [`${i}.png`, 700, 500] as [string, number, number]),
  );
  desk.saveSettings(plain);
  await desk.launch();
  await desk.drop(photos);
  await page.getByRole("button", { name: "Upscale 30 images" }).click();
  await expect(page.locator(".scan")).toBeVisible(); // the first tile has started
  await page.getByRole("button", { name: "Pause" }).click();
  await expect(page.getByRole("status")).toHaveText("Paused");
  await expect(page.locator(".scan.paused")).toBeVisible(); // marks the tile in progress
  await page.getByRole("button", { name: "Resume" }).click();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("button", { name: /^Upscale \d+ images?$/ })).toBeEnabled();
  await expect(page.locator(".scan")).toHaveCount(0);
  expect(desk.starts).toBe(1);
});

test("restarts an engine that ignores cancelling", async ({ page, desk }) => {
  const photos = await desk.pictures(["a.png", 700, 500]);
  desk.saveSettings(plain);
  await desk.launch();
  await desk.drop(photos);
  await expect(page.getByRole("button", { name: "Upscale 1 image" })).toBeEnabled();
  desk.swallow.add("job.start").add("job.cancel");
  // A swallowed request never gets its reply, like an engine that hangs.
  await page.getByRole("button", { name: "Upscale 1 image" }).click();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByRole("button", { name: "Upscale 1 image" })).toBeEnabled({
    timeout: 20_000,
  });
  expect(desk.starts).toBe(2);
  desk.swallow.clear();
  await page.getByRole("button", { name: "Upscale 1 image" }).click();
  await expect(page.getByRole("button", { name: "Show in folder" })).toBeVisible();
});

test("recovers when the engine crashes", async ({ page, desk }) => {
  const photos = await desk.pictures(["a.png", 200, 200]);
  desk.saveSettings(plain);
  await desk.launch();
  desk.swallow.add("image.open"); // still waiting for its reply when the engine dies
  await desk.drop(photos);
  await expect(page.getByRole("button", { name: "Upscale 1 image" })).toBeEnabled();
  desk.process!.kill("SIGKILL");
  await expect(page.getByRole("alert")).toContainText("stopped unexpectedly");
  desk.swallow.clear();
  await page.getByRole("button", { name: "Start the engine again" }).click();
  await page.getByRole("button", { name: "Upscale 1 image" }).click();
  await expect(page.getByRole("button", { name: "Show in folder" })).toBeVisible();
});

test("remembers settings and asks before quitting mid-job", async ({ page, desk }) => {
  const photos = await desk.pictures(
    ...Array.from({ length: 30 }, (_, i) => [`${i}.png`, 700, 500] as [string, number, number]),
  );
  desk.saveSettings(plain);
  await desk.launch();
  await page.getByText("WebP", { exact: true }).click();
  await expect
    .poll(() => JSON.parse(readFileSync(desk.path("config/settings.json"), "utf8")).upscale.format)
    .toBe("webp");
  await desk.drop(photos);
  await page.getByRole("button", { name: "Upscale 30 images" }).click();
  await expect(page.getByRole("button", { name: "Pause" })).toBeVisible();
  await desk.askToClose();
  await page.getByRole("button", { name: "Keep going" }).click();
  expect(desk.opened).toEqual([]);
  await desk.askToClose();
  await page.getByRole("button", { name: "Stop and quit" }).click();
  await expect.poll(() => desk.opened).toEqual(["destroyed"]);
});

test("has somewhere to save without a pictures folder", async ({ page, desk }) => {
  const photos = await desk.pictures(["a.png", 100, 100]);
  desk.saveSettings(plain);
  desk.hasPicturesFolder = false;
  await desk.launch();
  await desk.drop(photos);
  await page.getByRole("button", { name: "Upscale 1 image" }).click();
  await expect(page.getByRole("button", { name: "Show in folder" })).toBeVisible();
  expect(existsSync(desk.path("Upscaled/a_x4.png"))).toBe(true);
});

test("changes the blend after upscaling and saves it as a new file", async ({ page, desk }) => {
  const photos = await desk.pictures(["a.png", 200, 150]);
  desk.saveSettings(plain);
  await desk.launch();
  await desk.drop(photos);
  await page.getByRole("button", { name: "Upscale 1 image" }).click();
  await expect(page.getByRole("button", { name: "Show in folder" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save this blend" })).toBeHidden();
  await page.getByRole("slider", { name: /Blend with original/ }).fill("0.4");
  await expect(page.locator(".after")).toHaveCSS("opacity", "0.6");
  await page.getByRole("button", { name: "Save this blend" }).click();
  await expect(page.getByRole("button", { name: "Save this blend" })).toBeHidden();
  await expect(page.getByRole("button", { name: "Show in folder" })).toBeVisible();
  expect(existsSync(desk.path("Upscaled/a_x4.png"))).toBe(true);
  expect(existsSync(desk.path("Upscaled/a_x4_blend40.png"))).toBe(true);
});
