// Crash check. node crash.mjs start   begins a discussion and waits until it is half done.
// Kill the program, start it again, then: node crash.mjs resume OUTPUT_FOLDER
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const [, , part, out] = process.argv;
const base = "http://127.0.0.1:8765";
const browser = await chromium.launch({ channel: "msedge" });
const page = await browser.newPage({ viewport: { width: 1360, height: 860 } });
const button = (name) => page.getByRole("button", { name, exact: true });
if (part === "start") {
  await page.goto(base);
  await button("Discussion").click();
  await page.getByLabel("Your message").fill("Should a small local program store its data in SQLite or in plain files?");
  await button("Start discussion").click();
  await page.locator(".answer.gemma .text p").first().waitFor({ timeout: 90000 });
  console.log("answers so far:", await page.locator(".answer").count());
} else {
  const list = await (await fetch(base + "/api/conversations")).json();
  await page.goto(base + "/#" + list[0].id);
  await page.getByText("This discussion is not finished.").waitFor();
  const kept = await page.locator(".answer .text").allTextContents();
  await page.screenshot({ path: path.join(out, "8-after-crash.png") });
  await button("Continue discussion").click();
  await page.locator(".answer.conclusion footer").waitFor({ timeout: 120000 });
  const now = await page.locator(".answer .text").allTextContents();
  console.log("kept", kept.length, "now", now.length,
    "finished answers unchanged:", kept.slice(0, 2).every((t, i) => t === now[i]));
  await page.screenshot({ path: path.join(out, "9-continued.png") });
}
await browser.close();
