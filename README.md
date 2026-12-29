<div align="center">

# 立创 EDA 投产前独立审核与物理预审 Agent
### `lceda-preflight-agent`

[![tests](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B%20%C2%B7%20%E9%9B%B6%E7%AC%AC%E4%B8%89%E6%96%B9%E4%BE%9D%E8%B5%96-3776AB?logo=python&logoColor=white)
![立创EDA专业版](https://img.shields.io/badge/%E5%98%89%E7%AB%8B%E5%88%9B%20EDA%20%E4%B8%93%E4%B8%9A%E7%89%88-.eprj3%20%2F%20.epcb2%20%2F%20.esch2-0066FF)
![License Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-2EA44F)

> **#嘉立创EDA AI生态热身赛 · AI Agent 赛道开源项目**
>
> **「官方 DRC 显示 0 报错，板子打回来却直接烧板、虚焊漏锡、LDO 自激振荡？」**  
> 不管板子是人画的还是 AI 画的，**下单打样前**先交给它独立查一遍：物理断网、铺铜短路、图板网表错位、器件手册电容禁忌、嘉立创制造工艺与物理热场隐患——每条问题精确给出**位号、网络名、毫米坐标与几何/电气证据**。

[![🌐 3 秒免安装在线体验交互看板](https://img.shields.io/badge/%F0%9F%8C%90_3%E7%A7%92%E5%85%8D%E5%AE%89%E8%A3%85%E5%9C%A8%E7%BA%BF%E4%BD%93%E9%AA%8C%E4%BA%A4%E4%BA%92%E7%9C%8B%E6%9D%BF-GitHub_Pages-0EA5E9?style=for-the-badge)](https://fpj5085.github.io/lceda-preflight-agent/)
[![🎬 实机视频① AI硬件体检台](https://img.shields.io/badge/%F0%9F%8E%AC_%E5%AE%9E%E6%9C%BA%E8%A7%86%E9%A2%91%E2%91%A0-AI%E7%A1%AC%E4%BB%B6%E4%BD%93%E6%A3%80%E5%8F%B0_%C2%B7_%E5%85%89%E7%BB%98X--Ray%2B3D%E8%99%9A%E6%8B%9F%E9%80%9A%E7%94%B5-111827?style=for-the-badge)](https://v.douyin.com/kmUbuv90MiI/)
[![🎬 实机视频② 4层FOC电机板闭环](https://img.shields.io/badge/%F0%9F%8E%AC_%E5%AE%9E%E6%9C%BA%E8%A7%86%E9%A2%91%E2%91%A1-4%E5%B1%82FOC%E7%94%B5%E6%9C%BA%E6%9D%BF_3A%E7%83%A7%E7%BA%A2%E6%8B%A6%E6%88%AA%E9%97%AD%E7%8E%AF-E11D48?style=for-the-badge)](https://v.douyin.com/dOjBB7XkWz0/)

**⭐ 本仓库正按周持续开源解锁新模块（见下方路线图）——如果觉得对你有帮助，欢迎点击右上角 `Star` 收藏追更！**

<br/>

<img src="assets/preview/hero_closed_loop.gif" width="94%" alt="lceda-preflight-agent 实机闭环预览：原厂 DRC=0 物理热场拦截与自动修板降温" />

<sub>▲ <b>完整闭环内测实机画面</b>：原厂 DRC 0 报错的 4 层无刷电机驱动板，在免打板 3.0A 虚拟通电下暴露出 <code>0.30mm</code> 细线与串联单孔过热瓶颈（<code>80.7 mV / +13.2°C</code>），自动触发安全门拦截与副本几何重布（<code>1.15mm</code> 粗母线 + 3 并联过孔，压降直降 <code>-64.4%</code>）。</sub>

</div>

---

## 🔥 核心亮点与内测实机预览（打磨中 · 按周陆续开源）

> [!NOTE]
> **透明开发说明**：目前 `main` 分支已开源 **Week 1–3 纯标准库核心几何、原理图语义与嘉立创制造工艺引擎（`E1–E8` + `D1–D7`，79 项单测全绿，零依赖开箱即用）**。下方展示的 **可视化 AI 硬件体检工作台、光绘 X-Ray 漏锡透视、免打板 3D 虚拟通电与副本自动修板闭环** 均已在内部完成联调（与演示视频同源），正在按纯标准库脱敏规范与第三方开源板独立复现流程打磨，将按 [下方路线图](#-按周开源解锁路线图weekly-roadmap) 逐周推送上线——**先点个 ⭐ Star 不迷路！**

### 1. 给嘉立创 EDA 装上「光绘 X-Ray + 3D 虚拟通电」AI 体检台 *(内测打磨中 · 后续上线)*

<div align="center">
  <img src="assets/preview/workbench_xray_thermal.png" width="94%" alt="开源硬件体检工作台预览：光绘 X-Ray 查假盖油漏锡与 3D 虚拟通电实时热场" />
</div>

- **左半屏 · 实产光绘 `.GTS / .GBS` X-Ray 透视**：许多工程师在软件里勾选了「过孔盖油」，但芯片底部散热大焊盘为了上锡必须阻焊开窗，导出发厂 Gerber 时会把盘内过孔绿油一并剥光，回流焊锡膏顺孔漏走导致虚焊——在花钱打样前直接拿发厂光绘照 X 光抓出裸奔漏锡孔。
- **右半屏 · 免打板 `1→8A` 三维电热虚拟通电**：无需等待打板焊接，直接在铜皮几何网格上注入负载电流，实时查看压降 $\Delta V$、电流密度峰值热点、多颗并联过孔毫安级分流不均与采样环路频响。

### 2. 为什么「原厂 DRC = 0」不等于能投产？ *(3.0A 瓶颈拦截 vs 副本自动重布)*

<div align="center">
  <img src="assets/preview/foc_thermal_before_after.png" width="96%" alt="修复前 0.30mm 细线与单孔烧红拦截 vs 自动重布 1.15mm 母线与 3 并联孔降温 -64.4%" />
</div>

- **左图（拦截前）**：AI 或新手画板连通性与间距全部合法（**原厂 `DRC = 0 错`**），但电机相线仅用 `0.30 mm` 细线配单颗过孔换层，`3.0 A` 下峰值电流密度飙至 `372 A/mm²`，单孔挤满 `3000 mA`，被安全门红灯拦截。
- **右图（副本自动返工后）**：只在**工程副本**上自动拆除瓶颈旧线、底层重拉 `1.15 mm` 45° 粗母线并落 `3` 颗并联过孔分流，复验压降从 `80.7 mV` 降至 **`28.7 mV (-64.4%)`**，单孔电流降至安全区，且确保 **0 新增 DRC 退化**。

### 3. 安全门一票否决闭环 & 4 层实产真铜皮透视 *(内测打磨中 · 后续上线)*

<table>
  <tr>
    <td width="50%" align="center">
      <img src="assets/preview/closed_loop_prescription.png" width="100%" alt="安全门拦截回执与 0 退化自动修板处方" />
      <br/>
      <sub><b>① 安全门拦截与自动修板处方</b>：画板 AI 不能“自己给自己改考卷打满分”，独立门禁发现任何一项指标退化即自动回滚。</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/preview/gerber_4layer_stackup.png" width="100%" alt="4 层实产 Gerber 真铜皮三维叠层结构" />
      <br/>
      <sub><b>② 实产 4 层真铜皮叠层核验</b>：完整解析双面板与 4+ 层板（顶层信号 / 内层整地 / 内层电源岛 / 底层功率母线）跨层连通与回流。</sub>
    </td>
  </tr>
</table>

---

## 🎬 实机演示视频连载（持续更新） & 🌐 在线交互展台

> 无需下载安装，打开浏览器即可交互体验完整故障定位、物理仿真对比与独立回顾性验证数据；同时欢迎收看**实机操作连载视频**（系列实机视频持续连载更新中，欢迎点亮 ⭐ Star 与关注追更）：

| 入口 | 标题 / 定位 | 核心看点与直达链接 |
|---|---|---|
| **🌐 在线交互展台** | **3 秒免安装在线体验交互看板** *(GitHub Pages · 纯前端零外部 CDN)* | 交互点选 5 块示例/实战板毫米坐标故障与副本清零对比、免打板 `3.0A` 直流压降/并联过孔分流/Ngspice 示波器游标读数、4 厂商 5 模型复现矩阵与 20+20 块第三方原生板验证看板 👉 **[立即在线体验 ↗](https://fpj5085.github.io/lceda-preflight-agent/)** |
| **🎬 实机视频 ①** | **《给嘉立创装上 AI 硬件体检台！照光绘 X 光、1→8A 3D 虚拟通电、自动挪件修板》** *(工作台全景实操)* | 拆解散热大焊盘开窗剥离绿油导致的 10 颗「假盖油漏锡过孔」、红牌防呆锁死打样包、`1A→8A` 电流热场与示波器联动、撞框器件自动下移 `0.76 mm` 并 45° 重布 👉 **[观看抖音实机演示 ① ↗](https://v.douyin.com/kmUbuv90MiI/)** |
| **🎬 实机视频 ②** | **《AI 画完 4 层电机板 DRC 全绿，一通电就烧红？开源工具自动闭环》** *(AI 画板 + 物理返工闭环)* | AI 一气呵成画 4 层 FOC 无刷驱动板原厂 DRC `0` 报错，`3A` 虚拟通电抓出 `0.30 mm` 细线 `80.7 mV` 与单孔硬扛 `3A` 过热，安全门拦截并自动重布 `1.15 mm` 粗母线 + `3` 并联过孔，压降直降 `64.4%` 👉 **[观看抖音实机演示 ② ↗](https://v.douyin.com/dOjBB7XkWz0/)** |

---

## 🛡️ 它能帮你提前拦下哪些「DRC 盲区」？

| 常见打样翻车场景 | 原厂 DRC 能发现吗 | `lceda-preflight-agent` 拦截机制 | 当前开源状态 |
|---|---|---|---|
| 网络名误写成 `VCC3V3`、`VCC_3V3`、`vcc_3v3`，电源实际断成两截 | 通常不能 | **必改 (`E3`)** · 精确报出疑似被拆分的网络簇与各自涉及位号 | ✅ **已上线** |
| 铺铜挖空孤岛导致同网焊盘断路，或异网走线与 `POURED/FILL` 实心铜皮重叠短路 | 离线难直接读 | **必改 (`E5 / E6`)** · 纯标准库 2D 多边形（含挖空内环奇偶判定）精确解算物理断网与跨网短路 | ✅ **已上线** |
| 原理图改了网络或漏连悬空脚，但未同步更新到 PCB（图板网表不一致） | 仅看单侧易漏 | **必改 / 风险 (`E7`)** · 直接解析 `.esch2` 多页符号旋转镜像与导线交点并查集，逐脚核对 `.epcb2` | ✅ **已上线 (Week 2)** |
| `AMS1117 / LM1117` 输出只挂纯小容量 MLCC 导致环路自激振荡；或 `USB Type-C VBUS` 直挂 `>10µF` 电容引发热插拔浪涌跌落 | **完全不能** | **风险 (`E8`)** · 结合器件手册语义与 `0Ω` 跳线追踪，自动核算输出电容类型与 VBUS 接入总容值 | ✅ **已上线 (Week 2)** |
| 过孔孔环/钻孔低于嘉立创工艺下限、细密引脚阻焊桥断裂、常规贴片焊盘内盘中孔露铜漏锡、90° 直角酸角走线 | 部分或默认关闭 | **必改 / 建议 (`D1–D7`)** · 对齐嘉立创制造规范逐项核对，并与 **KiCad 10 官方 DRC** 交叉验证（[`docs/jlc_process_reference.md`](docs/jlc_process_reference.md) · [`docs/kicad_drc_crosscheck.md`](docs/kicad_drc_crosscheck.md)） | ✅ **已上线 (Week 3)** |
| AI 画板反复修出新 Bug；或缺少客观评测数据，不知道审核工具到底准不准 | 无 | **Agent `SKILL.md` 副本闭环 + 第三方开源板独立回顾性复核与留出验证 + 零依赖可视化交互看板** | 🔥 **打磨中 · 按周解锁** |

---

## 📅 按周开源解锁路线图（Weekly Roadmap）

为保证每一批开源代码均达到**「纯 Python 标准库零依赖 + 全量自动化单测全绿 + 零造假可复现数据」**标准，本项目按周分批迭代上线：

- [x] **立项基线 & Week 1（已开源）** — `.eprj3 / .epcb2` 只读板模型解析、官方 `lceda-pro` 无界面 CLI 实机核对（`crosscheck`）、焊盘世界坐标与带内孔铺铜 2D 几何引擎、物理断网 `E5` 与跨网/铺铜短路 `E6`（**`58 / 58` 测试通过**）
- [x] **Week 2（已开源）** — `.esch2` 多页原理图解析器（符号旋转镜像、多单元器件归并、T 型导线交点并查集）、图板网表一致性与未标 NC 悬空脚核对 `E7`、`1117` 稳压器低 ESR 振荡与 `USB Type-C VBUS` 浪涌电容语义规则 `E8`、新增 [`examples/02-electrical-faults`](examples/02-electrical-faults) 全套电气故障靶场（**`65 / 65` 测试通过**）
- [x] **Week 3（本次已上线！）** — 嘉立创制造与组装工艺规则集 `D1–D7`（[`docs/jlc_process_reference.md`](docs/jlc_process_reference.md)）、三级中文 `audit` 报告（附原工程 `SHA256` 零修改证明）、实机 CLI 核验记录（[`docs/verification_a1_eda_cli.md`](docs/verification_a1_eda_cli.md)）、[`examples/03-process-faults`](examples/03-process-faults) 工艺靶场与 [`examples/04-kicad-crosscheck`](examples/04-kicad-crosscheck) **KiCad 10 官方 DRC 双格式等价对照**（[`docs/kicad_drc_crosscheck.md`](docs/kicad_drc_crosscheck.md)，**`79 / 79` 测试通过**）
- [ ] **Week 4（打磨收尾中 · 即将解锁）** — 一键接入 Claude Code / Cursor / Codex 的参赛 **`skills/lceda-preflight-audit/SKILL.md`**、四阶段严格追加式副本自动修复闭环 `demo-loop` 与 [`ACCEPTANCE.md`](ACCEPTANCE.md) `A1–A6` 完整实证闭环
- [ ] **Week 5–6（重磅打磨中 · 点 ⭐ Star 订阅推送）** — 4 厂商 5 大模型（Gemini / GLM / DeepSeek / GPT）跨平台复现矩阵、**20 块第三方开源纯嘉立创原生板独立零调参回顾性复核报告**、4 层内电层负片分割槽解析与**零外部 CDN 单文件静态交互可视化看板**
- [ ] **Week 7–8 & 工作台扩展（持续演进中）** — 零交集未见 20 板留出验证与 **45 例受控故障 100% 召回率基准**、纯标准库空间索引百倍提速、铜层文字碰撞 `D8` / 二端被动自短接 `E9` / 晶振底部净空 `D9`，以及配套**光绘 X-Ray 与 3D 虚拟通电交互工作台**逐步开源
- [ ] **远期深水区架构提案（RFC-04 · 公开征集反馈中）** — 全域 `1 μm` 稠密布尔张量场、8 路并发无头 `lceda-pro` + `pcb_ImportSes` 递归闭环、严格字面网表零豁免守则、单帧 `1024×1024` VLM 微米级主裁决与全 BOM 晶体管级 `.tran 10p 50m uic` 瞬态 SPICE 综合（详见架构草案 [`docs/nextgen_deep_verification_rfc.md`](docs/nextgen_deep_verification_rfc.md)）

---

## ⚡ 30 秒快速开始与 4 例内置示例（当前 `main` 分支零依赖直接运行）

当前仓库**仅使用 Python 3.10+ 标准库**，无需 `pip install` 任何第三方依赖，克隆下来即可直接对立创 EDA 专业版 `.eprj3` 工程或 4 个内置自包含示例运行全量预审（100% 只读，运行结束自动校验原工程 `SHA256` 零修改）：

### 内置 4 个示例速查与预期退出码（直接点击目录查看）

| 示例工程 | 定位与覆盖规则 | 直接运行命令（复制即跑） | 预期检出 | 预期退出码 (`exit code`) |
|---|---|---|---|---|
| **[`examples/01-clean-board`](examples/01-clean-board)** | 干净合格双层基线板（验证零误报放行） | `python -m preflight audit examples/01-clean-board/01-clean-board.eprj3` | `必改 0 · 风险 0 · 建议 0` | **`0`**（全项通过，放行打样） |
| **[`examples/02-electrical-faults`](examples/02-electrical-faults)** | 原理图 + PCB 电气与手册语义故障靶场（`E1/E3/E4/E5/E6/E7/E8`） | `python -m preflight audit examples/02-electrical-faults/02-electrical-faults.eprj3` | `必改 9 · 风险 4 · 建议 0` | **`1`**（**预期拦截**，非崩溃） |
| **[`examples/03-process-faults`](examples/03-process-faults)** | 嘉立创制造与贴片工艺故障靶场（`D1–D7` 全覆盖；纯电气 `check` 零误报） | `python -m preflight audit examples/03-process-faults/03-process-faults.eprj3` | `必改 6 · 风险 0 · 建议 2` | **`1`**（**预期拦截**，非崩溃） |
| **[`examples/04-kicad-crosscheck`](examples/04-kicad-crosscheck)** | 与 **KiCad 10.0.7 官方 DRC** 逐条对照的双格式等价板（详见 [`docs/kicad_drc_crosscheck.md`](docs/kicad_drc_crosscheck.md)） | `python -m preflight audit examples/04-kicad-crosscheck/04-kicad-crosscheck.eprj3` | `必改 7 · 风险 1 · 建议 1` | **`1`**（**预期拦截**，非崩溃） |

> [!IMPORTANT]
> **关于命令行退出码（`exit code`）的特别说明**：
> - **`exit code 0`**：板卡零「必改」项，所有阻断级电气与工艺检查通过，可放行打样（如 `examples/01-clean-board`）。
> - **`exit code 1`（按设计返回，并非程序崩溃或工具出错）**：`examples/02-electrical-faults`、`examples/03-process-faults`、`examples/04-kicad-crosscheck` 均为故意注入投板缺陷的故障基准板，检出「必改」项后**按 CI / 投产前红牌门禁语义主动返回退出码 `1`**，方便直接集成到自动化流水线中阻断问题板流出；stdout 会完整打印位号、网络名、毫米坐标与 `原工程未修改（SHA256 一致）`。四个示例的 `audit` 退出码依次为 **`0, 1, 1, 1`**。

```bash
git clone https://github.com/Fpj5085/lceda-preflight-agent.git
cd lceda-preflight-agent

# 1. 一键运行全部 4 个内置示例（预期退出码依次为 0, 1, 1, 1；加 --out <目录> 可落盘三级中文报告与 JSON）
python -m preflight audit examples/01-clean-board/01-clean-board.eprj3
python -m preflight audit examples/02-electrical-faults/02-electrical-faults.eprj3
python -m preflight audit examples/03-process-faults/03-process-faults.eprj3
python -m preflight audit examples/04-kicad-crosscheck/04-kicad-crosscheck.eprj3

# 2. 检查你自己的立创 EDA 专业版工程（全量电气 + 嘉立创 D1–D7 工艺预审，支持中文表格或 --json）
python -m preflight audit <你的工程目录>/<工程名>.eprj3
python -m preflight audit <你的工程目录>/<工程名>.eprj3 --json

# 3. 仅运行电气规则或查看板卡统计概况（层数、元件数、焊盘、走线总长、过孔、铺铜、板框尺寸）
python -m preflight check   examples/02-electrical-faults/02-electrical-faults.eprj3
python -m preflight inspect examples/01-clean-board/01-clean-board.eprj3

# 4. 与本机官方 lceda-pro 4.1.128+ 命令行实机读取及官方 DRC 逐项对照（仅在临时副本上执行，结束后自动校验原工程 SHA256）
python -m preflight crosscheck <工程>.eprj3 --pcb PCB1 --exe <lceda-pro 可执行文件路径>

# 5. 运行全套 79 项自动化单元测试（标准库 unittest 或 pytest 均可）
python -m unittest discover -s tests -t . -v
```

### 真实终端输出示例（运行 `preflight check examples/02-electrical-faults/...` 实测输出，退出码 `1`）

```text
$ python -m preflight check examples/02-electrical-faults/02-electrical-faults.eprj3
PCB：Main
级别      规则  说明                                                                                                                                                             位号            网络                    坐标(mm)
--------  ----  ---------------------------------------------------------------------------------------------------------------------------------------------------------------  --------------  ----------------------  ---------------
必改 (9)
必改      E3    网络名 VCC_3V3 与 vcc_3v3 只有大小写不同，可能是同一网络被拆成了两个                                                                                             C1 R2 U1 U2     VCC_3V3 vcc_3v3         (10.16, 13.97)
必改      E4    网络 ORPHAN_CLK 有 1 条走线，但没有任何焊盘属于该网络（孤立铜）                                                                                                  -               ORPHAN_CLK              (33.02, 10.16)
必改      E5    网络 SIG_TX 的 2 个焊盘在铜皮上断成 2 组未连通：R1.2 ←×→ U1.3                                                                                                    R1 U1           SIG_TX                  (15.24, 16.51)
必改      E6    层 Top Layer 上网络 GND 与 SIG_OUT 发生物理短路（走线与实心铜皮重叠）                                                                                            -               GND SIG_OUT             (17.78, 13.97)
必改      E6    层 Top Layer 上网络 SIG_OUT 与 VCC_3V3 发生物理短路（走线与走线重叠）                                                                                            -               SIG_OUT VCC_3V3         (9.652, 13.97)
必改      E6    层 Top Layer 上网络 SIG_OUT 与 VCC_3V3 发生物理短路（走线与焊盘重叠）                                                                                            U1              SIG_OUT VCC_3V3         (10.16, 13.97)
必改      E7    图板网表不一致：R2.2 原理图未连网络，但 PCB 焊盘接了网络 SIG_FLOAT                                                                                               R2              SIG_FLOAT               (39.116, 17.78)
必改      E7    图板网表不一致：R3.1 原理图接网络 VCC_3V3，但 PCB 焊盘接网络 VCC3V3                                                                                              R3              VCC_3V3 VCC3V3          (37.084, 24.13)
必改      E7    图板网表不一致：R2.1 原理图接网络 VCC_3V3，但 PCB 焊盘接网络 vcc_3v3                                                                                             R2              VCC_3V3 vcc_3v3         (37.084, 17.78)
风险 (4)
风险      E1    网络 SIG_FLOAT 只连了 1 个焊盘 R2.2，没有走线、过孔或铺铜接到它，疑似悬空                                                                                        R2              SIG_FLOAT               (39.116, 17.78)
风险      E3    网络名 VCC3V3 与 VCC_3V3 与 vcc_3v3 仅差分隔符（下划线/连字符），疑似同一网络被拆开                                                                              C1 R2 R3 U1 U2  VCC3V3 VCC_3V3 vcc_3v3  (37.084, 24.13)
风险      E7    原理图引脚 R2.2 未连接任何导线或网络标签，且未标记悬空（NC）                                                                                                     R2              -                       (39.116, 17.78)
风险      E8    经典 1117 稳压器 U2（AMS1117-3.3）输出网络 VCC_3V3 仅挂纯小容量陶瓷电容 C1(0.1μF)（合计 0.1 μF，无钽电容/电解电容或串联阻尼电阻），ESR 过低存在环路自激振荡风险  C1 U2           VCC_3V3                 (12.7, 22.098)
```

---

## 🤝 交流反馈与追更指南

- **点亮 ⭐ Star**：每周新规则包、Agent `SKILL.md`、第三方开源板回顾性复核与留出验证数据、以及可视化体检工作台上线时，你可以在 GitHub 动态里第一时间收到更新。
- **提交 Issue / 真实翻车板**：如果你自己或 AI 画的嘉立创板子遇到过「DRC 全绿、打样翻车」的奇葩坑，欢迎在 Issues 分享现象，我们会将其纳入后续规则与公开召回率基准！

## 📄 许可证

本项目采用 [Apache-2.0](LICENSE) 开源许可证：允许自由使用、研究、修改与商业/生态集成，只需保留原作者版权与许可声明即可。

> *注：为便于嘉立创 EDA 生态与开发者自由集成复用，本项目已于 `2026-12-23` 由早期视频介绍中的 `AGPL-3.0` 升级放宽为商业与生态友好的 `Apache-2.0` 开源许可证。*
