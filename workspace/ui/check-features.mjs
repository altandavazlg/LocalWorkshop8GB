// Search, pins, projects, export and joining videos in a real browser, with the real models.
// node check-features.mjs OUTPUT_FOLDER   The data folder must contain the chats "Harbour clips" (with at
// least two finished videos) and "Old recipe talk" (long, with the word Safranbolu in the 8th message).
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const out = process.argv[2];
const home = process.env.WORKSHOP_URL ?? "http://127.0.0.1:8765";
const browser = await chromium.launch({ channel: "msedge" });
const page = await browser.newPage({ viewport: { width: 1360, height: 860 } });
const problems = [];
page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
page.on("pageerror", (e) => problems.push(String(e)));
page.on("dialog", (d) => (d.type() === "prompt" ? d.accept("Boat house") : d.accept()));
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
const ask = async (text) => {
  await box.fill(text);
  await box.press("Enter");
  await button("Stop").waitFor();
  await button("Stop").waitFor({ state: "detached", timeout: 90000 });
};
const must = (ok, what) => { if (!ok) throw new Error(what); };

await page.goto(home);
await page.locator("select[aria-label=Model] option", { hasText: "Qwen" }).first().waitFor({ state: "attached" });
await step("search opens the right place", async () => {
  await page.getByLabel("Search all chats").fill("SAFRANBOLU'dan".slice(0, 10));
  await page.locator(".results button").first().waitFor();
  await shot("1-search");
  await page.locator(".results button", { hasText: "Old recipe talk" }).click();
  const found = page.locator("article.found");
  await found.waitFor();
  must((await found.innerText()).includes("Safranbolu"), "wrong message");
  await page.waitForTimeout(600);
  const b = await found.boundingBox();
  must(b.y > 0 && b.y + b.height < 860, "not in view: " + JSON.stringify(b));
  await shot("2-found");
  await page.getByLabel("Search all chats").fill("");
});
await step("pin", async () => {
  await page.locator(".sidebar li", { hasText: "Old recipe talk" }).hover();
  await button("Pin Old recipe talk").click();
  await page.locator(".sidebar h2", { hasText: "Pinned" }).waitFor();
});
await step("project with a file", async () => {
  await page.locator(".sidebar h2 button", { hasText: "New" }).click();
  await page.locator("h1", { hasText: "Boat house" }).waitFor();
  await page.setInputFiles("input[type=file]", { name: "house.txt", mimeType: "text/plain",
    buffer: Buffer.from("The boat house has 7 windows. The door is painted orange.") });
  await page.getByText("In use").waitFor();
  await button("New chat in this project").click();
  await ask("What colour is the door? One word.");
  must(/orange/i.test(await page.locator(".answer .text").last().innerText()), "the file was not used");
  await page.getByText("Files of Boat house").waitFor();
  await shot("3-project-chat");
  await page.locator(".sidebar .title", { hasText: "Boat house" }).click();
  await page.locator(".chats button").first().waitFor();
  await shot("4-project");
});
await step("move a chat into the project and out", async () => {
  await page.locator(".sidebar .title", { hasText: "Harbour clips" }).click();
  await page.getByLabel("Project").selectOption({ label: "Boat house" });
  await page.getByText("Files of Boat house").waitFor();
  await page.getByLabel("Project").selectOption({ label: "No project" });
  await page.getByText("Files of Boat house").waitFor({ state: "detached" });
});
await step("join videos", async () => {
  await button("Join with others").first().click();
  const dialog = page.getByRole("dialog", { name: "Join videos" });
  await dialog.getByRole("button", { name: "Add", exact: true }).nth(1).click();
  await dialog.getByLabel("End of clip 1").fill("2,5");
  await dialog.getByLabel("Between the clips").selectOption("0.5");
  await dialog.getByText(/Together about/).waitFor();
  await page.waitForTimeout(800);
  await shot("5-join");
  await dialog.getByRole("button", { name: "Join", exact: true }).click();
  await page.getByText(/joined from 2 videos/).waitFor({ timeout: 60000 });
  await page.waitForTimeout(500);
  await shot("6-joined");
  console.log("     ", await page.getByText(/joined from 2 videos/).innerText());
  await button("Change and join again").click();
  must(await dialog.getByLabel("End of clip 1").inputValue() === "2.5", "the earlier choice is missing");
  await dialog.getByRole("button", { name: "Move clip 1 down" }).click();
  await dialog.getByRole("button", { name: "Close" }).click();
});
await step("save as Word and PDF", async () => {
  await page.locator(".sidebar .title", { hasText: "Old recipe talk" }).first().click();
  for (const kind of ["Word", "PDF"]) {
    const [file] = await Promise.all([page.waitForEvent("download"), button("Save as " + kind).click()]);
    await file.saveAs(path.join(out, file.suggestedFilename()));
    console.log("     ", file.suggestedFilename(), fs.statSync(path.join(out, file.suggestedFilename())).size);
  }
});
await step("narrow", async () => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.setViewportSize({ width: 480, height: 860 });
  await page.waitForTimeout(300);
  await shot("7-narrow");
  must(await page.evaluate(() => document.documentElement.scrollWidth) <= 480, "wider than the window");
});
await step("delete the project, keep its chat", async () => {
  await page.setViewportSize({ width: 1360, height: 860 });
  await page.locator(".sidebar .title", { hasText: "Boat house" }).hover();
  await button("Delete Boat house").click();
  await page.locator(".sidebar .title", { hasText: "Boat house" }).waitFor({ state: "detached" });
  must(await page.locator(".sidebar .title").count() >= 3, "a chat is missing");
});
console.log("problems:", JSON.stringify(problems));
await browser.close();
