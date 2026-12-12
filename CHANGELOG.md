# 更新日志

## 2026-12-12 · 读板模块（第 1 批）

- `preflight.records`：逐行记录解析；同 id 以最后一条为准、空主体视为已删除。
- `preflight.project`：从 .eprj3 清单定位 PCB 文档（按文件内 PCB DOCHEAD 的 uuid 对应）。
- `preflight.board`：统一板模型（mm）——铜层、元件与位号、焊盘网络、走线、过孔、铺铜、板框外接尺寸。
- 命令行 `python -m preflight inspect`；11 项单元测试（合成工程，不含任何真实板文件）；GitHub Actions 自动测试。

## 2026-12-12 · 立项

- 建立仓库：README、目标验收表、AGPL-3.0 许可证。
