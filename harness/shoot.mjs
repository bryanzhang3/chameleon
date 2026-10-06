// Screenshot an HTML page (contact sheet) with Playwright.
//   node harness/shoot.mjs <html> <out.png> [width] [chunkHeight]
// With chunkHeight, writes <out>_0.png, <out>_1.png, ... so tall sheets stay readable.
import { chromium } from "playwright";
import path from "node:path";
const [html, png, width = "1400", chunk = "0"] = process.argv.slice(2);
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: Number(width), height: 900 } });
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
await page.goto("file://" + path.resolve(html));
await page.waitForLoadState("networkidle");
const broken = await page.evaluate(() => [...document.images].filter((i) => !i.complete || i.naturalWidth === 0).map((i) => i.src));
const files = [];
const total = await page.evaluate(() => document.documentElement.scrollHeight);
if (Number(chunk) > 0) {
  for (let y = 0, i = 0; y < total; y += Number(chunk), i++) {
    const f = png.replace(/\.png$/, `_${i}.png`);
    await page.screenshot({ path: f, fullPage: true, clip: { x: 0, y, width: Number(width), height: Math.min(Number(chunk), total - y) } });
    files.push(f);
  }
} else {
  await page.screenshot({ path: png, fullPage: true });
  files.push(png);
}
console.log(JSON.stringify({ files, images: await page.evaluate(() => document.images.length), broken, errors }));
await browser.close();
