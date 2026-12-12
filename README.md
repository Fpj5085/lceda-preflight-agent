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

## 当前状态

项目刚立项，按周迭代，进度见 [`ACCEPTANCE.md`](ACCEPTANCE.md) 与 [`CHANGELOG.md`](CHANGELOG.md)。

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 读板：`.eprj3` → 统一板模型。已完成纯文件读取（不需打开 EDA）；官方 `lceda-pro` 无界面命令行接入中 | 进行中 |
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
