# 立创 EDA 投产前独立审核 Agent（LCEDA Preflight Agent）

[![tests](https://github.com/Fpj5085/lceda-preflight-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Fpj5085/lceda-preflight-agent/actions/workflows/ci.yml)

> #嘉立创EDA AI生态热身赛 · AI Agent 赛道

## 一句话定位

板子不管是人画的还是 AI 画的，**下单前**都交给它独立查一遍：断网、短路、封装、工艺、丝印……
每条问题给出位号、网络名、坐标和证据，并且**用盲测数据公开说明它报的错有多准**。

## 为什么要"独立"审核

- 官方 DRC 只管间距与连通，"DRC 为 0"不等于能投产；
- 画板 AI 自己给自己打分，容易"按考卷改到满分"；
- 本项目只读不改原工程，用独立规则 + 交叉核对（如与 KiCad 官方检查对照）给出结论，
  所有修改只在副本上进行并复查。

## 预期效果：它能帮你拦住什么

> 下面是**目标效果**，随开发逐步兑现；每项完成后会在 [`ACCEPTANCE.md`](ACCEPTANCE.md) 附上可复现证据。

**官方 DRC 显示 0 错误，板子却打回来不能用？** 这些坑 DRC 往往不管：

| 常见翻车 | DRC 能发现吗 | 本项目目标 |
|---|---|---|
| 网络名写成 `VCC3V3` 和 `VCC_3V3`，两段电源其实没连上 | 通常不能 | 必改 · 报出两个网络及各自连接的位号 |
| 极性电容 / 二极管封装 1 脚和原理图反了 | 不能 | 必改 · 报出位号与引脚对照 |
| 芯片引脚在原理图上悬空，PCB 上也没人接 | 不能 | 风险 · 区分"有意不接"与"漏接" |
| 过孔孔环、钻孔小于嘉立创工艺下限，下单被加价或拒单 | 部分 | 必改 · 按嘉立创工艺参数逐项核对 |
| 丝印压在焊盘上，焊接后看不清位号 | 部分 | 建议 · 给出坐标 |
| 退耦电容离芯片电源脚太远 | 不能 | 建议 · 报出距离与芯片 |

**一条命令出报告**（示意，格式以实际输出为准）：

```text
$ python -m preflight audit 我的板子.eprj3

必改 (2)
  [NET] VCC3V3 与 VCC_3V3 疑似同一电源被拆开：U1.3 / C5.1 ←×→ U2.1 / C9.1
  [AR]  过孔 (12.70, 8.89) mm 孔环 0.08 mm < 嘉立创下限 0.13 mm
风险 (1)
  [PIN] U3.12 (EN) 原理图未连接，且未标记"不连接"
建议 (3)
  ...
报告已写入 out/报告.md · 原工程未修改（SHA256 一致）
```

**和"AI 自己给自己打分"不同**：本项目会在作者**没参与设计**的真实开源板上做盲测，
由独立评审逐条判定对错，**公开报错准确率和统计区间**——报得准不准，用数据说话。

觉得有用的话，点个 ⭐ Star 跟进进度，每周都会有新模块上线。

## 当前状态

项目刚立项，按周迭代，进度见 [`ACCEPTANCE.md`](ACCEPTANCE.md) 与 [`CHANGELOG.md`](CHANGELOG.md)。

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 读板：`.eprj3` → 统一板模型。纯文件读取 + 官方 `lceda-pro` 无界面对照（`crosscheck`）已完成，样例板逐项一致 | 进行中 |
| 2 | 电气规则：断网 / 短路 / 悬空 / 网络名 | 待开始 |
| 3 | 工艺规则：孔环 / 钻孔 / 阻焊 / 丝印；报告分 必改 / 风险 / 建议 三级 | 待开始 |
| 4 | Agent Skill 闭环：审核 → 修改建议 → 改副本 → 复查 | 待开始 |
| 5 | 多模型实测矩阵 + 准确率汇总 + 演示视频 | 待开始 |

## 环境要求

- 嘉立创 EDA 专业版（含官方 `lceda-pro` 命令行）
- Python 3.10+

## 快速开始

当前只依赖 Python 标准库，无需安装第三方包。

```bash
# 读取工程，输出板子概况（只读，不会修改工程文件）
python -m preflight inspect <工程目录>/<工程名>.eprj3

# 工程里有多个 PCB 时指定其一，并导出完整板模型
python -m preflight inspect <工程>.eprj3 --pcb PCB1 --json board.json

# 与官方 lceda-pro 实机读取逐项对照，并附官方 DRC（需嘉立创 EDA 专业版 4.1.128+）
# 只在工程副本上打开；结束后自动核对原工程文件未被改动
python -m preflight crosscheck <工程>.eprj3 --pcb PCB1 --exe <lceda-pro 可执行文件路径>

# 电气规则检查：单点网络 / 未接网络的焊盘 / 网络名异常 / 孤立铜（纯离线，不需要打开 EDA）
# 有"必改"级问题时退出码为 1，方便接进脚本或 CI
python -m preflight check <工程>.eprj3 --pcb PCB1          # 中文表格
python -m preflight check <工程>.eprj3 --pcb PCB1 --json   # JSON

# 运行自动化测试
python -m unittest discover -s tests -t . -v
```

输出示例（一块 2 层小车控制板）：

```json
{"pcb": "PCB1", "copper_layers": 2, "components": 20, "tracks": 302,
 "track_length_mm": 1440.97, "vias": 38, "pours": 2, "nets": 20,
 "board_size_mm": [99.06, 48.26], "warnings": 0}
```

## 许可证

[AGPL-3.0](LICENSE)：可自由使用与修改，但分发或以网络服务形式提供时须同样开源并保留原作者署名。
