// Collects the licenses of all packages in the finished interface: they must be passed on with it.
import { execSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const folders = execSync("npm ls --omit=dev --all --parseable", { encoding: "utf8" }).split(/\r?\n/)
  .filter((f) => f.includes("node_modules") && !f.includes("@types"));
const parts = [...new Set(folders)].map((folder) => {
  const { name, version, license } = JSON.parse(fs.readFileSync(path.join(folder, "package.json"), "utf8"));
  const file = fs.readdirSync(folder).find((f) => /^licen[cs]e/i.test(f));
  if (!file) throw new Error(`${name} has no license file`);
  return `${name} ${version} (${license})\n\n${fs.readFileSync(path.join(folder, file), "utf8").trim()}\n`;
});
fs.mkdirSync("public", { recursive: true });
fs.writeFileSync("public/licenses.txt",
  "The interface of Local AI Workshop contains these packages.\n\n" + parts.sort().join("\n" + "-".repeat(80) + "\n\n"));
console.log(parts.length, "licenses");
