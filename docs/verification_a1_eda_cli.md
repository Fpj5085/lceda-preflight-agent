# A1 验收实证：官方 `lceda-pro` 命令行实机无界面对照记录

> `#嘉立创EDA AI生态热身赛` · 对应 [`ACCEPTANCE.md`](../ACCEPTANCE.md) 第 `A1` 项

本文档记录 `python -m preflight crosscheck` 调用嘉立创 EDA 专业版官方 `lceda-pro` 命令行（无界面 `--headless` 模式），对仓库内 3 个开箱示例工程进行**离线解析 vs 官方实机运行时 API 读取**逐项核对的真实输出与可复现步骤。

---

## 1. 安全隔离与自动发现机制

`preflight/eda_cli.py` 在代码层强制执行以下只读安全约定：

1. **零私有路径硬编码**：依次通过 `--exe` 参数、环境变量 `LCEDA_PRO_EXE`、`PATH` 检索与操作系统标准程序目录自动发现 `lceda-pro` 可执行文件。
2. **仅打开独立临时副本**：调用 `lceda-pro open --path <临时目录副本> --headless` 前先把工程完整复制到系统临时目录，绝不让编辑器直接挂载原工程目录（避免 `.eprj3` 双向同步改写用户文件）。
3. **会话归属校验与自动销毁**：结束（含异常或超时）前调用 `session list` 核查 `origin != "user"`，仅对自己创建的无界面会话执行 `session close --session <id> --destroy`，绝不触碰用户已打开的桌面窗口。
4. **原工程 SHA256 双重校验**：执行前后对原工程全部文件计算 `project_sha256`，一旦发现任意字节变化立即抛出 `ORIGINAL_CHANGED` 并返回非零退出码。

---

## 2. 复现命令

配置好嘉立创 EDA 专业版（4.1.128+）后，在仓库根目录执行：

```bash
# 方式 1：通过环境变量指定官方 CLI（Windows PowerShell 可用 $env:LCEDA_PRO_EXE="..."）
export LCEDA_PRO_EXE="/path/to/lceda-pro"

# 核对 3 个示例工程（自动复制临时副本、无界面加载 PCB、核对 5 类图元并运行官方 DRC）
python -m preflight crosscheck examples/01-clean-board/01-clean-board.eprj3
python -m preflight crosscheck examples/02-electrical-faults/02-electrical-faults.eprj3
python -m preflight crosscheck examples/03-process-faults/03-process-faults.eprj3
```

实机桥接环境诊断（`lceda-pro doctor`）：

```json
{
  "connected": true,
  "bridgeVersion": "4.1.128.eafc08c8",
  "versionMatch": true
}
```

---

## 3. 三块示例板实机逐项核对结果总表

| 工程案例 | 元件 (`file/live`) | 走线 (`file/live`) | 过孔 (`file/live`) | 铺铜 (`file/live`) | 网络 (`file/live`) | 已知加载差异 (`known_differences`) | `match` | 官方 DRC 条数 | 原工程 `project_sha256`（前后一致） |
|---|---|---|---|---|---|---|---|---|---|
| `01-clean-board` | `3 / 3` | `9 / 9` | `2 / 2` | `1 / 1` | `4 / 4` | `[]` | **`true`** | `0` | `7a82e143f2350b790add39197ea5fd4e4d18b283f1c3813e3ee4f04d579c3838` |
| `02-electrical-faults` | `7 / 7` | `24 / 24` | `4 / 4` | `1 / 1` | `9 / 8` | `nets: ["vcc_3v3"]` | **`true`** | `16` | `4f2b8627115eaecbc4c04025554e5025b02e13ffd71c5f5a38e570e32037d39b` |
| `03-process-faults` | `4 / 4` | `18 / 18` | `7 / 7` | `1 / 1` | `4 / 4` | `[]` | **`true`** | `9` | `0c5687cd7d1b892dcff8909deeca1e456f2f7d74aa780396a185c03e99c59f80` |

> **实机核对发现的两个引擎加载规律（均已纳入 `known_differences` 并在单测覆盖）**：
> 1. **微残段丢弃**：文件中长度 `< 0.005 mm`（约 `0.2 mil`）的极短走线残段在嘉立创 EDA 加载时会被引擎自动丢弃，`board.py` 标记为 `micro: true`。
> 2. **大小写网络名运行时合并**：`02-electrical-faults` 为验证 `E3` 故意同时注入了 `VCC_3V3` 与 `vcc_3v3` 两个网络记录；官方 `lceda-pro` 加载至内存后，`pcb_Net.getAllNetsId()` 按大小写不敏感合并为 `VCC_3V3`（因此文件静态网络 9 个、实机内存网络 8 个，`vcc_3v3` 被精确识别为已知大小写合并差异），这也反过来印证了离线 `E3` 规则在文件级提前拦截大小写混用网络名的必要性。

---

## 4. 官方 DRC 与本项目独立预审的互补性验证

在实机 `crosscheck` 返回的 `official_drc` 字段中可以看到：

- **`01-clean-board`**：官方 DRC 报 `0` 项，本项目 `audit` 报 `0` 项（双方零误报一致）。
- **`02-electrical-faults`**：官方 DRC 检出 `Clearance Error`（跨网走线/焊盘/实心铜皮 `Fill Region` 短路）与 `Connection Error`（`ORPHAN_CLK` 孤立走线、`SIG_TX` 断网），但**不会检出** `VCC_3V3` 与 `VCC3V3` 仅差下划线的电源网拆分（`E3`）、原理图悬空未标 NC 引脚与图板失步（`E7`），以及 `AMS1117-3.3` 输出仅挂 `0.1 μF` 纯陶瓷电容的环路自激风险（`E8`）——这些全部由本项目 `E3/E7/E8` 补齐。
- **`03-process-faults`**：官方 DRC 按板内默认 `RULE` 检出走线过细、过孔尺寸与板边间距，但**不会按嘉立创常规非塞孔工艺拦截**打在 `C1.2` 常规贴片焊盘内的盘中孔漏锡风险（`D6`）、细间距过扩阻焊开窗导致的 `0.000 mm` 绿油桥断裂（`D6`）以及 `90°` 自由走线直角拐角（`D7`）——这些全部由本项目 `D1–D7` 工艺规则补齐。
