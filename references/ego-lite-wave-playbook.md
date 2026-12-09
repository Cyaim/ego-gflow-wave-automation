# ego(lite) v2.3.1 浏览器波次调度实战手册

本手册基于 `citrolabs/ego-lite` 官方 `ego-browser` v2.3.1 规范编写，用于在 **不打扰前台人工浏览、继承日常 Chrome 登录态** 的前提下，驱动 Google Flow / Gemini / 自定义创作台完成并发波次执行与缺失素材补下。

---

## 一、核心规则（严禁踩坑）

1. **先确认安装与版本**：首次在会话中使用 `ego(lite)` 前，运行 `ego-browser skill` 核对本机版本与输出尾行 `[ego-browser:skill] end of guide`。
2. **这不是 Playwright**：
   - 只使用官方 `TaskSpace` / `Page` / `FileChooser` / `mouse` / `keyboard` API；
   - **禁止**调用不存在的 `locator()`、`getByRole()`、`context()`、`expect()`、`route()`；
   - 超出内置 API 的操作，使用 `page.evaluate()` 或 `page.cdp()`。
3. **One Goal, One TaskSpace（单目标单空间）**：
   - 一个批量生产任务只建一个命名 `TaskSpace`（如 `"gflow-wave-20261209"`），各轮次用 `useTaskSpace(name)` 续接；
   - 卡死或异常时在当前空间内恢复，不要无脑狂建新空间。
4. **并发 Tab 硬上限 ≤ 5**：
   - 同一个 `TaskSpace` 同时打开的 `Page` 不超过 5 个（波次推荐 **2–3 个并发 Tab**，留 1–2 个余量给弹窗或项目检查）；
   - 通过 `createTaskSpace()` 创建的空间已自带 `p1`，切勿浪费 `p1` 又另开标签；
   - 用完的辅助 `Page` 及时 `await page.close()`；全部波次结束后**必须在新一轮调用 `await task.finish({ keep: [] })`** 清理空间。
5. **绝对不关闭 `(user)` 标签页**：输出尾行标有 `(user)` 的页面归用户所有，不可擅自关闭。

---

## 二、Windows PowerShell 执行铁律（必须遵守）

- **PowerShell 没有 heredoc**，且 PowerShell 5.1 的管道与 `-e` 双引号会破坏脚本与中文字符（导致 `SyntaxError: await is only valid...` 或中文乱码）。
- **唯一推荐方式**：把每一轮完整 ES Module 脚本写成 **UTF-8 `.mjs` 文件**（如 `round-01.mjs`、`round-02.mjs`），再用正斜杠 `file:///` 路径运行：
  ```powershell
  ego-browser nodejs -e "await import('file:///C:/Users/<name>/workspace/ego-rounds/round-01.mjs')"
  ```
- **运行环境特性**：
  - `ego-browser` 脚本**不继承 shell 当前工作目录**，也**不继承 `process.env`**；所有输入/输出路径必须写**正斜杠绝对路径**（如 `C:/work/wave_01_manifest.json`）。
  - 加载 Node 内置模块需用动态导入：`const fs = await import("node:fs/promises");`。
  - 每一轮新建独立文件（`round-01.mjs` → `round-02.mjs`），不要修改覆盖旧轮次脚本后重跑。

---

## 三、波次调度常用代码模式（Verified v2.3.1 API）

### 1. 幂等接管 / 恢复已有 TaskSpace（同时兼容 v2.2.1 与 v2.3+）
```js
const _createSpace = typeof createTaskSpace === "function" ? createTaskSpace : taskSpace;
const _useSpace = typeof useTaskSpace === "function" ? useTaskSpace : taskSpace;

const SPACE = "gflow-wave-01";
const existing = (await listTaskSpaces()).find((s) => s.name === SPACE);
const task = !existing
  ? await _createSpace(SPACE)
  : existing.ownership === "user"
    ? await claimTaskSpace(existing.id)
    : existing.ownership === "agentDelegatedToUser"
      ? await takeOverTaskSpace(existing.id)
      : await _useSpace(existing.id);

const page = (await task.pages())[0] ?? (await task.adopt((await task.tabs())[0].page));
```

### 2. 单 Space 多 Tab 波次并行（≤ 5 Tabs）
```js
const fs = await import("node:fs/promises");
const manifest = JSON.parse(await fs.readFile("C:/path/to/wave_01_manifest.json", "utf8"));
const maxTabs = Math.min(3, manifest.length, 5);

const pages = [task.page("p1")];
while (pages.length < maxTabs) {
  pages.push(await task.newPage());
}

await Promise.all(
  pages.map((page, i) => page.goto("https://labs.google/fx/tools/flow"))
);

// 用轻量语义 Snapshot 观察页面（勿用 screenshot 替代能用 snapshot 看清的状态）
for (let i = 0; i < pages.length; i++) {
  console.log(`=== TAB ${pages[i].label} ===`);
  console.log(await pages[i].snapshot());
}
```

### 3. 遇登录 / 验证码的人机协同（Hand-off）
```js
const url = await page.url();
if (/accounts\.google\.com|signin|login/i.test(url)) {
  console.log(JSON.stringify({ status: "LOGIN_REQUIRED", url }));
  await task.handOff(); // 立即交回控制权给用户，严禁猜测凭据或绕过验证码
}
```
用户完成登录后，下一轮脚本调用：
```js
const task = await takeOverTaskSpace("gflow-wave-01");
const userPage = task.userPage();
console.log(await userPage.snapshot());
```

### 4. 本地参考图上传（无反复弹窗）
- 页面已存在 `<input type="file">` 时直接注入绝对路径：
  ```js
  await page.setInputFiles("input[type=file]", ["C:/abs/path/ref_01.png"]);
  ```
- 点击按钮后才弹出文件选择器时先监听再点击：
  ```js
  const chooserPromise = page.waitForFileChooser({ timeout: 10_000 });
  await page.click("@18");
  const chooser = await chooserPromise;
  await chooser.setFiles(["C:/abs/path/ref_01.png"]);
  ```

### 5. 带浏览器 Cookie 直下（解决 403 / 补下 `missing_media_ids` 图片）
```js
// 方式 A：已知同源/带 Cookie 媒体直链，直接落盘为二进制文件
await page.fetch("https://lh3.googleusercontent.com/...", {
  saveAs: "C:/abs/path/outputs/IMG01_recovered.png",
});

// 方式 B：点击网页原生下载按钮捕获下载事件（必须在当前 round 结束前 saveAs！）
const dlPromise = page.waitForEvent("download", { timeout: 30_000 });
await page.click("loc=role:button[name*='Download']");
const download = await dlPromise;
await download.saveAs("C:/abs/path/outputs/IMG01_recovered.png");
```

### 6. 一键 0 额外积分捞回 Flow 超时未入本地库的已扣费视频（`emit-flow-recover`）
当 `gflow` 提交后因回包超时返回 `charged: maybe`、`gflow.db` 无该条 `media_id` 但余额已扣时，直接运行：
```powershell
python "<SKILL_DIR>/scripts/ego_wave_bridge.py" emit-flow-recover \
  --project-id "<FLOW_PROJECT_UUID>" \
  --index 0 \
  --out-mp4 ./outputs/recovered_clip.mp4 \
  --execute
```
该命令会自动在独立 `TaskSpace` 打开 Flow 项目页 → 切到 `Videos` 标签 → 点开第 `index` 条（`0` 为最新）→ 提取预签名直链 → 自动关闭 `TaskSpace` → 通过 `requests` 校验落盘并删除临时链接文件。

### 7. 波次全部收尾（必须在新一轮执行）
```js
const task = await useTaskSpace("gflow-wave-01");
await task.finish({ keep: [] });
```
