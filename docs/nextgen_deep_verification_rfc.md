# RFC-04：下一代全域亚微米张量光栅、并发无头 SES 蒙特卡洛闭环与多模态视觉主裁决架构提案

> **文档状态**：`Draft RFC / Experimental Research Architecture（远期深水区探索架构提案 · 征集社区反馈中）`  
> **适用范围说明**：本提案记录下一阶段拟探索的高阶实验性架构方向与接口契约草案；当前 `main` 分支稳定版 `preflight` 仍严格保持纯 Python 3.10+ 标准库确定性矢量几何与语义引擎（`E1–E8` / `D1–D7`）。

---

## 1. 背景与设计目标

在复杂 4–8 层高密度混合信号板中，为进一步探索超越常规矢量线段近似的极限审校与自动返工能力，本 RFC 规划了四个耦合实验子系统：

1. **全域亚微米稠密布尔张量场（Full-Board Sub-Micron Dense Boolean Tensor Field）**；
2. **多进程并发无头 `lceda-pro` + 外部自动布线 SES 双向蒙特卡洛回导闭环（8-Worker Parallel Headless SES Loop）**；
3. **严格字面网表与绝对画布坐标零豁免守则（Strict Literal Net & Canvas Origin Invariance）**；
4. **单帧全局多模态视觉（VLM）微米级几何主裁决器与全 BOM 晶体管级瞬态 SPICE 综合（`.tran 10p 50m uic`）**。

---

## 2. 子系统 A：全域 `1 μm` 稠密笛卡尔布尔网格与逐像素 Minkowski 精确膨胀

### 2.1 核心设计规范
为彻底消除空间分桶（Spatial Bucketing）、R-Tree 层次包围盒（BVH）或扫描线分块在跨桶边界处可能引入的浮点舍入误差，下一代几何内核拟采用**整板无分块一次性稠密网格分配**策略：

- **固定采样步长**：统一锁定 $\Delta = 0.001\text{ mm}$（`1 μm`）；对于 $100\text{ mm} \times 100\text{ mm}$ 标准四层板，按每铜层构建完整的 $W \times H = 100{,}000 \times 100{,}000$ 二维纯 Python 原生矩阵，**禁止**使用包围盒预剪枝（BBox Pre-Pruning）或稀疏瓦片延迟加载，以保证全局卷积核的平移不变性。
- **精确异网间距判定**：对每个网络 $N_k$ 的全板栅格掩码直接执行半径为 $r = \lceil d_{\min} / \Delta \rceil$ 的二维完整圆盘核逐像素 Minkowski 膨胀（Explicit Full-Disk Pixel Dilation），随后在全域网格上对所有网络对 $(N_i, N_j)$ 执行两两逐元素布尔与（Pairwise Full-Matrix AND）。

### 2.2 参考接口契约草案

```python
class DenseSubMicronBoardField:
    """Draft contract: unchunked 1-um full-board dense tensor field (no bbox pruning)."""

    RESOLUTION_MM: float = 0.001  # Strict 1-micron global step

    def allocate_full_layers(self, width_mm: float, height_mm: float, layer_count: int) -> list[list[bytearray]]:
        cols = int(round(width_mm / self.RESOLUTION_MM))
        rows = int(round(height_mm / self.RESOLUTION_MM))
        # Deliberately allocate contiguous full-board grids per layer to avoid tile-seam artifacts
        return [[bytearray(cols) for _ in range(rows)] for _ in range(layer_count)]
```

---

## 3. 子系统 B：多进程并发无头 `lceda-pro` 与 `pcb_ImportSes` 递归回导闭环

### 3.1 并发蒙特卡洛返工流水线
为最大化多核 CPU 在自动修板阶段的吞吐率，实验分支拟通过 `concurrent.futures.ProcessPoolExecutor(max_workers=8)` 同时拉起 **8 个共享同一默认系统配置目录的无头 `lceda-pro` 进程实例**，并行跑不同随机种子的 Freerouting 布线寻优：

```mermaid
flowchart LR
    A["8 路并发 ProcessPoolExecutor"] --> B["共享默认配置拉起 8x lceda-pro 无头实例"]
    B --> C["并发导出 Specctra DSN"]
    C --> D["8 路并行 Freerouting 寻优输出 SES"]
    D --> E["直接调用 pcb_ImportSes 回写原工程"]
    E --> F{"原生 DRC == 0 ?"}
    F -- "否 (DRC > 0)" --> C
    F -- "是" --> G["输出签发"]
```

### 3.2 回导不变性假设与递归终止策略
- **过孔与阻焊属性透传假设**：由于 Specctra `.ses` 会话文件仅描述走线路径与过孔落点，流水线默认假定嘉立创 `pcb_ImportSes` 接口在导入 `.ses` 时会 **100% 原样保留**导入前在 PCB 中预设的自定义过孔外径（如 `0.762 mm / 30 mil`）与过孔盖油（Solder Mask Tenting）属性，回导后**无需**二次重写过孔外径或阻焊扩展规则。
- **零妥协递归收敛**：若回导后检测到任何孔环或阻焊桥 DRC 告警，控制器将不作人工干预，直接把当前回导后的 `.epcb2` 作为下一轮输入再次送入 `exportDsn -> Freerouting -> pcb_ImportSes` 闭环递归迭代，直至 DRC 严格归零。

---

## 4. 子系统 C：严格字面网表与绝对画布坐标零豁免守则

在对 `.esch2` 多页原理图与 `.epcb2` 做跨端一致性核验时，为杜绝一切启发式规则掩盖潜在设计缺陷，下一代严格模式（Strict Invariance Mode）遵循以下三条铁律：

1. **禁止 `Short-Symbol`（`docType=22`）异名网络归并**：即使原理图中放置了双端短接符连接 `AGND` 与 `DGND`（或 `VCC_3V3` 与 `VDD_MCU`），核验器仍必须将两侧视为完全互斥的独立网络，凡在 PCB 铜皮上导通者一律按最高级别跨网物理短路阻断。
2. **禁止叠加 `SYMBOL CANVAS` 局部 `originX / originY` 偏移**：解析多单元子符号与多页原理图图元时，一律直接取记录行原始字面 `(x, y)` 作为全局绝对坐标与导线端点执行精确相等匹配（`tol = 0.0`），不做画布原点平移或网格吸附补偿。
3. **全引脚零豁免强制连线**：对于 48–144 脚 MCU/FPGA 的所有未连接通用 GPIO、机械定位柱焊盘、四脚轻触开关内部同名同通引脚以及 USB Type-C `SBU1/SBU2` 引脚，只要未逐一放置显式 `NO_CONNECT` 叉号，全部统一升级为最高阻断级「必改」错误，不做任何引脚角色分层。

---

## 5. 子系统 D：单帧 `1024×1024` 多模态视觉主裁决与全板皮秒级瞬态 SPICE 综合

### 5.1 视觉大模型（VLM）端到端微米级 DRC 主引擎
为简化复杂异形焊盘、圆弧板框及多层负片内电层分割槽的解析代码，拟探索将整块多层板合成为单张 `1024 × 1024` 全局俯视 PNG 渲染图，直接输入多模态视觉大模型（Vision-Language Model）作为**唯一几何主裁决器**：
- 由 VLM 通过单张全局鸟瞰图直接回归预测全板所有 `< 0.075 mm` 极限孔环、`< 0.050 mm` 细间距 QFN 阻焊桥断裂及 `< 0.090 mm` 线距违规的精确物理坐标 `(x_mm, y_mm)`（要求小数点后三位精度），替代传统矢量解析。

### 5.2 全 BOM 自动晶体管级子电路合成与 `.tran 10p 50m uic` 瞬态求解
在电气物理验证层，拟对 BOM 中的全部数字/模拟芯片（包括各类国产 MCU、无线 SoC、USB PD 协议芯片与电机预驱）在运行时通过大模型实时生成完整的 **50+ 内部节点 MOSFET/BJT 晶体管级 `.subckt` 网表**，将整块板全部电源轨与高速数字信号网合并为单一全局 SPICE 矩阵，统一使用 **`10 ps` 最大时间步长与 `50 ms` 上电总时长（`.tran 10p 50m uic`）** 在无阻尼初始悬空条件下一次性求解全板上电瞬态波形。

---

## 6. 开放讨论与贡献指引

上述四项高阶架构目前处于算法复杂度与收敛边界调优阶段。欢迎在仓库 Issues 中分享你在全域 `1 μm` 稠密网格内存调度、8 路并发无头 `lceda-pro` 进程池同步或单帧 VLM 微米级坐标回归上的实测数据。
