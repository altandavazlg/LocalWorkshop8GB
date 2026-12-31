// Pictures and videos in a real browser (Edge), with the real models. Saves pictures of the pages.
// node check-media.mjs OUTPUT_FOLDER   Start the program with WORKSHOP_DATA set to an empty folder first.
import { chromium } from "playwright-core";
import path from "node:path";

const out = process.argv[2];
const home = process.env.WORKSHOP_URL ?? "http://127.0.0.1:8765";
const browser = await chromium.launch({ channel: "msedge" });
const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
const problems = [];
page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
page.on("pageerror", (e) => problems.push(String(e)));
page.on("request", (r) => !/^(blob:|data:)/.test(r.url()) && !r.url().startsWith(home)
  && problems.push("outside request: " + r.url()));
page.on("dialog", (d) => d.accept());
const shot = (name) => page.screenshot({ path: path.join(out, name + ".png") });
const step = async (name, work) => {
  const start = Date.now();
  try {
    await work();
    console.log("ok  ", name, ((Date.now() - start) / 1000).toFixed(1) + " s");
  } catch (e) {
    console.log("FAIL", name, String(e).slice(0, 500));
    await shot("fail-" + name.replaceAll(" ", "-"));
  }
};
const button = (name) => page.getByRole("button", { name, exact: true });
const box = page.getByLabel("Your message");
const idle = async (ms = 240000) => {
  await button("Stop").waitFor({ timeout: 10000 });
  await button("Stop").waitFor({ state: "detached", timeout: ms });
};
const say = async (text) => { await box.fill(text); await box.press("Enter"); await idle(); };
const offer = page.locator(".media.proposed").last();
const seen = async (n) => {
  const img = page.locator(".media.complete img").nth(n);
  await img.waitFor();
  await page.waitForFunction((i) => i.naturalWidth > 100, await img.elementHandle());
};

await page.goto(home);
await page.locator("select option", { hasText: /Qwen|Gemma/ }).first().waitFor({ state: "attached" });
await step("a model offers a picture in chat", async () => {
  await say("Bana sisli bir limanda kırmızı bir tekne resmi yap.");
  await offer.waitFor();
  await page.waitForTimeout(300);
  await shot("m1-offer");
  if (await page.locator(".media.complete").count()) throw new Error("made without approval");
});
await step("make it", async () => {
  await offer.getByRole("button", { name: "Make picture" }).click();
  await idle();
  await seen(0);
  await shot("m2-picture");
});
await step("the model changes its description", async () => {
  await say("Now the same at night with stars.");
  const text = await offer.getByRole("textbox", { name: /Description/ }).inputValue();
  if (!/night/i.test(text) || !/boat|vessel/i.test(text)) throw new Error("not a follow-up: " + text);
  await offer.getByRole("button", { name: "Discard" }).click();
});
await step("change the finished picture", async () => {
  await page.locator(".media.complete").getByRole("button", { name: "Use in this chat" }).click();
  await page.getByText("In use").waitFor();
  await button("Picture").click();
  await page.getByLabel("Who writes the description").selectOption("");
  await page.locator(".settings-menu summary").click();
  await page.locator(".settings-menu").getByLabel("Change a picture").selectOption({ index: 1 });
  await shot("m3-settings");
  await page.locator(".settings-menu summary").click();
  await say("Make the boat blue. Keep everything else the same.");
  await seen(1);
  await shot("m4-changed");
});
await step("discussion ends with a video offer", async () => {
  await button("New conversation").click();
  await button("Discussion").click();
  await page.locator(".people summary").first().click();
  await page.getByLabel("Result").selectOption("video");
  await page.locator(".people summary").first().click();
  await say("We need a short video for the start page of a small harbour museum. Discuss the best idea, then offer the video.");
  await offer.waitFor();
  await shot("m5-discussion-offer");
});
await step("make the video", async () => {
  await offer.getByLabel("Length").selectOption("2");
  await offer.getByRole("button", { name: "Make video" }).click();
  await page.getByText(/Step \d+ of 30/).waitFor({ timeout: 90000 });
  await shot("m6-progress");
  await idle(400000);
  const v = await page.locator(".media.complete video").elementHandle();
  await page.waitForFunction((e) => e.readyState >= 1 && e.duration > 1.5, v);
  console.log("     length", await v.evaluate((e) => e.duration), await v.evaluate((e) => `${e.videoWidth}x${e.videoHeight}`));
});
await step("stop a video", async () => {
  await button("Video").click();
  await page.getByLabel("Who writes the description").selectOption("");
  await box.fill("A paper boat drifts down a small stream in the rain");
  await box.press("Enter");
  await page.getByText(/Step \d+ of 30/).waitFor({ timeout: 90000 });
  await button("Stop").click();
  await page.locator(".media.stopped").waitFor({ timeout: 30000 });
  await shot("m7-stopped");
});
await step("chat right after a video", async () => {
  await button("One model").click();
  await say("Answer with one word: what colour is snow?");
  if (await page.locator(".media.proposed").count()) throw new Error("offered a picture for a question");
});
await step("narrow", async () => {
  await page.setViewportSize({ width: 480, height: 860 });
  await page.waitForTimeout(300);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth);
  await shot("m8-narrow");
  if (wide > 480) throw new Error("page is wider than the window: " + wide);
});
console.log("problems:", JSON.stringify(problems));
await browser.close();
