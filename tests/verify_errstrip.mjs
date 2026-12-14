/* 一次性 UI 验证：errstrip 关闭按钮 + 关闭记忆 + 新告警重现（验证后可删）。
   运行：node tests/verify_errstrip.mjs http://127.0.0.1:8799 */
import path from "path";
import { createRequire } from "module";
import { execSync } from "child_process";

const require = createRequire(import.meta.url);
let chromium;
try {
  ({ chromium } = require("playwright"));
} catch {
  const globalRoot = execSync("npm root -g", { encoding: "utf8" }).trim();
  ({ chromium } = require(path.join(globalRoot, "playwright")));
}

const BASE = process.argv[2] || "http://127.0.0.1:8799";
const results = [];
const ok = (name, pass, detail = "") => {
  results.push({ name, pass });
  console.log(`${pass ? "PASS" : "FAIL"} | ${name}${detail ? " | " + detail : ""}`);
};

const browser = await chromium.launch({ headless: true });
const ctx = await browser.newContext();
const page = await ctx.newPage();
await page.goto(BASE);
await page.waitForSelector(".errstrip", { timeout: 10000 })
  .catch(() => {});

/* 临时服务副本的数据里旧告警已被清除（errors=[]），注入一条模拟新告警验证 UI 行为 */
await page.evaluate(() => {
  localStorage.removeItem("kimi_errstrip_dismissed");
});
await page.evaluate(() => {
  // 直接调用渲染函数注入一条告警（与 /api/usage 返回 errors=[msg] 等价）
  renderErrStrip(["[2026-09-12 10:00] [zcode] db read failed: disk I/O error"]);
});
await page.waitForSelector(".errstrip");
ok("横幅渲染", await page.locator(".errstrip").count() === 1);
ok("横幅含关闭按钮", await page.locator(".errstrip-close").count() === 1);
ok("横幅含消息内容", (await page.locator(".errstrip-msg").textContent()).includes("db read failed"));

/* 关闭 → 消失 + localStorage 记住签名 */
await page.click(".errstrip-close");
await page.waitForTimeout(100);
ok("点击关闭后横幅消失", await page.locator(".errstrip").count() === 0);
const dismissed = await page.evaluate(() => JSON.parse(localStorage.getItem("kimi_errstrip_dismissed") || "null"));
ok("关闭签名写入 localStorage", !!dismissed && dismissed.sig.includes("db read failed"));

/* 模拟下一次轮询重绘（renderStatus 内部调用）：同一批告警不得重现 */
await page.evaluate(() => {
  renderErrStrip(["[2026-09-12 10:00] [zcode] db read failed: disk I/O error"]);
});
ok("同一批告警轮询后不再重现", await page.locator(".errstrip").count() === 0);

/* 时间戳刷新（同内容）也不重现 */
await page.evaluate(() => {
  renderErrStrip(["[2026-09-12 11:00] [zcode] db read failed: disk I/O error"]);
});
ok("同内容仅时间戳不同也不重现", await page.locator(".errstrip").count() === 0);

/* 新告警（不同内容）必须重现 */
await page.evaluate(() => {
  renderErrStrip(["[2026-09-12 12:00] save: MemoryError（系统虚拟内存不足）"]);
});
ok("新告警正常显示", await page.locator(".errstrip").count() === 1);

/* 服务端返回空 errors 时（重启后）横幅不再出现 */
await page.evaluate(() => {
  renderErrStrip([]);
});
ok("errors 为空时横幅移除", await page.locator(".errstrip").count() === 0);

await browser.close();
const fails = results.filter(r => !r.pass).length;
console.log(`\n结果: ${results.length - fails} passed, ${fails} failed`);
process.exit(fails ? 1 : 0);
