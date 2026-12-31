// Uses the running program in a real browser (Edge), with the real models, and saves pictures.
// node check.mjs OUTPUT_FOLDER   Start the program with WORKSHOP_DATA set to an empty folder first.
import { chromium } from "playwright-core";
import path from "node:path";

const out = process.argv[2];
const home = process.env.WORKSHOP_URL ?? "http://127.0.0.1:8765";
const samples = path.resolve("../../logs/stage0/samples");
const browser = await chromium.launch({ channel: "msedge" });
const page = await browser.newPage({ viewport: { width: 1360, height: 860 } });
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
    console.log("FAIL", name, String(e).slice(0, 400));
    await shot("fail-" + name.replaceAll(" ", "-"));
  }
};
const button = (name) => page.getByRole("button", { name, exact: true });
const box = page.getByLabel("Your message");
const idle = () => button("Stop").waitFor({ state: "detached", timeout: 150000 });

await page.goto(home);
await page.getByLabel("Model", { exact: true }).waitFor();
await step("start page", async () => {
  await page.locator("select option", { hasText: /Qwen|Gemma/ }).first().waitFor({ state: "attached" });
  await shot("1-start");
});
await step("chat", async () => {
  await box.fill("Write a Python function that returns the median of a list, then a small table of "
    + "three test cases. Also show this picture: ![x](http://example.test/leak.png)");
  await box.press("Enter");
  await button("Stop").waitFor();
  await idle();
  await page.locator(".answer pre").first().waitFor();
  await page.waitForFunction(() => !document.title.startsWith("Write a Python") // named by the small model
    && !document.querySelector("header")?.textContent.includes("Write a Python"), null, { timeout: 30000 });
  await shot("2-chat");
});
await step("stop and answer again", async () => {
  await box.fill("Write 2000 words about fog.");
  await box.press("Enter");
  await page.waitForFunction(() => document.querySelectorAll(".answer .text")[1]?.textContent.length > 100, null, { timeout: 60000 });
  await button("Stop").click();
  await page.getByText("Stopped by you.").waitFor();
  await button("Try again").waitFor();
});
await step("picture", async () => {
  await page.setInputFiles("input[type=file]", path.join(samples, "flux2-klein-4b-run1.png"));
  await page.getByText("In use").waitFor();
  await box.fill("What is in this picture? One sentence.");
  await box.press("Enter");
  await button("Stop").waitFor();
  await idle();
  await page.getByText("qwen3.5:9b ·").first().waitFor();
});
await step("scan and review", async () => {
  await button("New conversation").click();
  await page.setInputFiles("input[type=file]", path.join(samples, "pdf/3-mixed.pdf"));
  await page.getByText("Check the text, then approve it").waitFor({ timeout: 90000 });
  await button("Check text").click();
  await button("Next").click();
  await page.waitForTimeout(400);
  await shot("3-review");
  const review = page.locator(".review");
  await review.getByLabel("PDF reader").selectOption("fast");
  await button("Re-read PDF").click();
  await review.locator(".words small").getByText("Plain text (pypdfium2)").waitFor({ timeout: 30000 });
  await review.locator('button:has-text("Approve this text"):not([disabled])').waitFor({ timeout: 30000 });
  await review.getByLabel("PDF reader").selectOption("ocr");
  await button("Re-read PDF").click();
  await review.locator(".words small").getByText("CPU OCR (Docling RapidOCR)").waitFor({ timeout: 90000 });
  await review.locator('button:has-text("Approve this text"):not([disabled])').waitFor({ timeout: 90000 });
  await button("Approve this text").click();
  await page.getByText("In use").waitFor();
});
await step("discussion", async () => {
  await button("Discussion").click();
  await box.fill("Which of the missing or unfinished parts should be made first, and why?");
  await button("Start discussion").click();
  await page.locator(".answer.gemma .text p").first().waitFor({ timeout: 90000 });
  await page.reload(); // work must go on without the page
  await button("Stop").waitFor();
  await idle();
  await page.locator(".answer.conclusion").waitFor();
  await page.waitForTimeout(500);
  await shot("4-discussion");
  // Sending a follow-up prompt compacts the completed discussion down to topic + conclusion.
  await button("One model").click();
  await box.fill("In one sentence, confirm the top priority.");
  await box.press("Enter");
  await button("Stop").waitFor();
  await idle();
  const answers = await page.locator(".answer").count();
  if (answers !== 2) throw new Error("expected conclusion + follow-up (2 answers), got " + answers);
  if (await page.locator(".answer.conclusion").count() !== 1) throw new Error("conclusion disappeared");
  await page.getByText("How they got there").click();
  await shot("4-compacted");
});
await step("own settings", async () => {
  await button("New conversation").click();
  await button("Discussion").click();
  await page.locator(".people summary").first().click();
  const names = page.locator(".people").first();
  for (const c of await names.locator("input[type=checkbox]").all()) await c.uncheck();
  for (const n of [/abliterated/i, /Gemma/]) await names.locator("label", { hasText: n }).first().locator("input").check();
  await page.getByLabel("Rounds of replies").selectOption("0");
  await page.getByLabel("Conclusion by").selectOption({ index: 1 });
  await shot("5-people");
  await page.locator(".people summary").first().click();
  await page.locator(".options summary").click();
  await page.getByLabel("Temperature").selectOption("0.3");
  await page.getByLabel("Reasoning").selectOption("off");
  await page.getByLabel("Context limit").selectOption("16384");
  await shot("5-options");
  await page.locator(".options summary").click();
  await box.fill("Tea or coffee for a long evening of work?");
  await button("Start discussion").click();
  await button("Stop").waitFor();
  await idle();
  await page.locator(".answer.conclusion footer").waitFor();
  const n = await page.locator(".answer").count();
  if (n !== 3) throw new Error("expected 3 answers, got " + n);
  const id = new URL(page.url()).hash.slice(1);
  const c = await (await fetch(home + "/api/conversations/" + id)).json();
  for (const m of c.messages.filter((m) => m.role === "assistant")) {
    if (m.meta.ctx !== 16384 || m.meta.options.temperature !== 0.3) throw new Error(JSON.stringify(m.meta));
  }
  await shot("5-own-settings");
  await page.locator(".options summary").click();
  await page.locator(".options").getByText("Back to standard").click();
  await page.locator(".options summary").click();
});
await step("improve a prompt", async () => {
  await button("New conversation").click();
  await button("One model").click();
  const mine = "make me a email to landlord heating broken 3 days";
  await box.fill(mine);
  await button("Improve prompt").click();
  await button("Back to my words").waitFor({ timeout: 30000 });
  console.log("     ->", JSON.stringify(await box.inputValue()));
  await shot("5-improved");
  await button("Back to my words").click();
  if (await box.inputValue() !== mine) throw new Error("own words were lost");
  await box.fill("");
});
await step("settings", async () => {
  await button("Settings").click();
  const names = page.getByLabel("Name new conversations");
  await names.uncheck();
  await page.waitForTimeout(300);
  await page.reload();
  await button("Settings").click();
  if (await names.isChecked()) throw new Error("the setting was not kept");
  await names.check();
  await shot("5-settings");
  await button("Close").click();
});
await step("models", async () => {
  await button("Models on this computer").click();
  await page.waitForTimeout(300);
  await shot("5-models");
  await button("Close").click();
});
await step("dark and narrow", async () => {
  await button("Discussion").click(); // both menus are there only in a discussion
  await page.emulateMedia({ colorScheme: "dark" });
  await shot("6-dark");
  await page.setViewportSize({ width: 480, height: 860 });
  const wide = await page.evaluate(() => document.documentElement.scrollWidth);
  await shot("7-narrow");
  for (const n of [0, 1]) {
    const pop = page.locator(".people").nth(n);
    await pop.locator("summary").click();
    const b = await pop.locator("> div").boundingBox();
    if (b.x < 0 || b.x + b.width > 480 || b.y < 0) throw new Error("menu outside the window: " + JSON.stringify(b));
    await shot("7-menu-" + n);
    await pop.locator("summary").click();
  }
  if (wide > 480) throw new Error("page is wider than the window: " + wide);
});
console.log("problems:", JSON.stringify(problems));
await browser.close();
