import { expect, test } from "@playwright/test";

// prefix-pressure is synthetic and emits kv.snapshot, so the grid has owned and shared blocks.
test("the KV grid names the block under the pointer and highlights a selected request", async ({ page }) => {
  await page.goto("/?run=prefix-pressure");
  const grid = page.getByLabel("KV block grid");
  const canvas = grid.locator("canvas");

  const ownedPixels = () =>
    canvas.evaluate((canvas: HTMLCanvasElement) => {
      const css = getComputedStyle(canvas);
      const colours = new Set(
        Array.from({ length: 10 }, (_, i) => parseInt(css.getPropertyValue(`--kv-owner-${i}`).trim().slice(1), 16)),
      );
      const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
      let n = 0;
      for (let i = 0; i < data.length; i += 4) if (colours.has((data[i]! << 16) | (data[i + 1]! << 8) | data[i + 2]!)) n++;
      return n;
    });
  await expect.poll(ownedPixels, { message: "owned blocks drawn in owner colours" }).toBeGreaterThan(100);

  await canvas.hover({ position: { x: 2, y: 2 } });
  await expect(grid.locator("[data-readout]")).toHaveText(/^block 0: /);

  await page.keyboard.press("Space"); // pause, so the row stays in the Running tab
  const row = page.locator("tr[data-row]").first();
  const rid = await row.getAttribute("data-row");
  await page.mouse.move(0, 0);
  await row.click();
  await expect(row).toHaveAttribute("data-selected", "true");
  await expect(grid.locator("[data-readout]")).toHaveText(new RegExp(`^${rid} owns \\d+ blocks alone$`));
  await row.click();
  await expect(row).not.toHaveAttribute("data-selected");
});
