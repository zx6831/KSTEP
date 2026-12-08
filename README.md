<div align="center">

<img src="docs/assets/readme/hero-banner.svg" alt="KSTEP 刻阶 · 加密货币永续合约量化交易与研究工作台" width="100%" />

<p>
  <img src="https://img.shields.io/badge/Release-V1.1-00BE91?style=flat-square" alt="Release V1.1" />
  <img src="https://img.shields.io/badge/Market-Crypto%20USDT%20Perpetuals-00BE91?style=flat-square" alt="Crypto Perpetuals" />
  <img src="https://img.shields.io/badge/Backend-FastAPI%20%2B%20WebSocket%20%2B%20Systemd-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Desktop-PySide6%20WebEngine%20%2B%20React%2019-171A20?style=flat-square&logo=react&logoColor=61DAFB" alt="WebEngine + React 19" />
  <img src="https://img.shields.io/badge/Tunnel-Cloudflare%20QUIC%20%2F%20SSH-F38020?style=flat-square&logo=cloudflare&logoColor=white" alt="Cloudflare Tunnel" />
  <img src="https://img.shields.io/badge/Deploy-Nginx%20Zero--Downtime-009639?style=flat-square&logo=nginx&logoColor=white" alt="Nginx" />
  <img src="https://img.shields.io/badge/Python-3.10~3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python" />
</p>

<p>
  <a href="#v11-更新亮点">V1.1 亮点</a> •
  <a href="#工作台功能一览">功能一览</a> •
  <a href="#界面展示">界面展示</a> •
  <a href="#端到端分离架构">系统架构</a> •
  <a href="#快速开始">快速开始</a> •
  <a href="#零停机发布与运维">部署与运维</a> •
  <a href="#项目目录结构">目录结构</a>
</p>

</div>

---

## 项目简介

**KSTEP 刻阶** 是一套面向**加密货币永续合约**的云端托管与现代桌面量化工作台，采用 **「可插拔交易所网关 + 云端无头多账户核心 + WebSocket 旁路多币种行情层 + Nginx 独立不可变前端 + Cloudflare QUIC 加密隧道 + PySide6 WebEngine 桌面工作台」** 的全链路分离架构：

- **云端核心与客户端解耦**：多账户核心与托管状态运行在远端独立 Systemd 服务中；关闭桌面窗口、网络波动或热发布前端与 WebSocket 旁路均不影响云端持续运行。
- **交易所适配层可插拔**：行情订阅与私有账户接口封装在独立网关层，可按需切换不同交易所或券商 API，上层工作台协议与界面保持统一。
- **单通道统一行情与低冗余推送**：上游将 Ticker、五档盘口与 7 周期实时 K 线复用至单通道 WebSocket；旁路网关汇聚热门永续多币种行情与 7 周期 LRU 自动退订。
- **本机回测与数据管理独立执行**：CTA 回测与历史数据管理运行在本机独立 Worker 进程中，采用冻结行情快照保证结果可复现，不与云端交易线程争抢资源。



## 工作台功能一览

以下为桌面工作台前端直接提供的全部核心入口：

| 前端入口 | 核心功能说明 |
| --- | --- |
| **首页 · 行情与交易** | 120+ 永续合约实时行情列表（内置 166 种离线矢量币种/资产图标、全部 / 自选 / 搜索排序与 24h 缩略走势）、一键平滑展开 7 周期 K 线（先播放展开动效再衔接加载骨架屏，支持 `1m` ~ `1d` + 均线 / 成交量 / 全屏）、实时五档盘口与买卖深度条、全仓 / 逐仓杠杆切换、限价 / 市价下单、量子噪音仓位滑块、紧凑列宽的底部实时仓位 / 当前委托 / 成交记录 / 委托历史 / 系统日志 |
| **CTA 策略** | 云端托管多币种 CTA 实例统一管理入口（与全站统一的悬浮圆角卡片风格），支持按合约筛选、任意合约建仓、启停控制、参数配置与实时触发进度 / 日志 / 成交监控 |
| **回测** | 本机独立运行的多币种历史回测工作台，仅基于本地行情缓存并在启动前自动校验本地区间覆盖，自动注入合约规格，展示核心绩效指标卡、双纵轴净值与回撤叠加图、逐年表现、每日盈亏分析、历史回测记录快速恢复与成交 CSV 导出 |
| **数据管理** | 本机多合约历史数据工作台，支持多币种 1m / 1h 覆盖跨度与缺口检测、单币种及批量增量同步最新收盘 K 线、按区间查看与导出历史数据，以及只读查看云端数据概况 |
| **多账户切换与账户分析** | 顶部一键在多模拟账户与实盘账户间切换；右侧实时展示账户权益、可用余额、占用保证金与浮动盈亏，配备精简的「账户分析」与「编辑账户」图标按钮，内置连续净值曲线与交互式每日盈亏日历 |
| **工作台设置与动效** | 顶部栏齿轮设置弹窗支持切换「同一标签页（默认，带平滑动效导航条 + 4 页骨架屏 + `Frozen` 温缓存）」/「独立窗口」打开方式，以及查看/直编 `.remote-quant/connection.json`（支持 `SSH 别名` 实时解析 `~/.ssh/config` 与 `显式 IP / 密钥` 双模式）；亮色 / 暗色双主题无刷新切换 |

---

## 界面展示

> 以下截图均采自实际线上运行版本。

### 1. 主交易工作台（亮色 / 暗色双主题）

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/assets/readme/workbench-light.png" alt="KSTEP 刻阶 亮色主题主交易台" width="100%" />
      <br />
      <sub><b>亮色主题 · 多币种实时行情首页</b>（内置 166 种矢量币种图标、24h 走势缩略图、量子滑块下单区、精简账户图标与紧凑仓位表）</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/assets/readme/workbench-dark.png" alt="KSTEP 刻阶 暗色主题主交易台" width="100%" />
      <br />
      <sub><b>暗色主题 · 一键无刷新切换</b>（顶部齿轮设置入口、<code>JetBrains Mono</code> 等宽数字排版与高对比涨跌语义色）</sub>
    </td>
  </tr>
</table>

### 2. 展开多周期 K 线与实时五档盘口

<p align="center">
  <img src="docs/assets/readme/workbench-kline.png" alt="KSTEP 刻阶 展开 K 线与五档订单簿" width="100%" />
  <br />
  <sub><b>展开 K 线视图</b>：先播放平滑展开动效再衔接骨架屏加载，支持 <code>1分 / 5分 / 15分 / 1时 / 4时 / 1日</code> 多周期实时切换、均线与成交量叠加、全屏模式及五档实时订单簿</sub>
</p>

### 3. CTA 策略工作台（V1.1 统一风格）

<p align="center">
  <img src="docs/assets/readme/workbench-cta.png" alt="KSTEP 刻阶 CTA 策略工作台" width="100%" />
  <br />
  <sub><b>CTA 策略管理页面</b>：统一至 KSTEP 悬浮圆角卡片体系，支持按合约筛选多币种实例与启停控制，右侧展示实时持仓、已实现/浮动盈亏、开平仓历史、触发进度、参数变量与运行日志</sub>
</p>

### 4. CTA 回测工作台

<p align="center">
  <img src="docs/assets/readme/workbench-backtest-hd.png" alt="KSTEP 刻阶 CTA 回测工作台" width="100%" />
  <br />
  <sub><b>CTA 回测页面</b>：多合约自动规格注入与本地行情覆盖校验、核心绩效指标卡片、双纵轴净值与回撤叠加图、右侧参数与交易成本折叠面板、本机历史回测快速加载与一键运行</sub>
</p>

### 5. 数据管理工作台

<p align="center">
  <img src="docs/assets/readme/workbench-data.png" alt="KSTEP 刻阶 数据管理工作台" width="100%" />
  <br />
  <sub><b>数据管理页面</b>：多合约本地行情库存与服务器只读概况切换、连续覆盖时间轴与缺口检测、单币种及批量增量同步、多周期库存查看导出及实时 K 线预览</sub>
</p>

### 6. 账户分析（净值曲线与盈亏日历）

<p align="center">
  <img src="docs/assets/readme/workbench-account-analysis.png" alt="KSTEP 刻阶 实盘账户分析界面" width="100%" />
  <br />
  <sub><b>账户分析页面</b>：总权益与累计收益率指标、支持累计收益率/账户权益切换的双纵轴盈亏与回撤曲线、按日汇总的交互式盈亏日历及逐笔成交明细</sub>
</p>


---

## 端到端分离架构

<p align="center">
  <img src="docs/assets/readme/architecture-overview.svg" alt="KSTEP 刻阶 云端托管与本地研究分离架构" width="100%" />
</p>

### 实时 WebSocket 推送与传输链路

```mermaid
flowchart LR
    EX["交易所公共行情 WS<br/>(可插拔网关 · 20s Ping / 45s 静默重连)"]

    subgraph SERVER["云端托管主机 (仅监听 127.0.0.1)"]
        direction TB
        CORE["无头多账户核心池<br/>(独立账本 · 1× 合并 WS · 全仓/逐仓保证金)"]
        PUB["多币种公共行情汇聚<br/>(热门永续 Ticker + 五档盘口 + 7周期 LRU)"]
        STREAM["FastAPI + WebSocket 旁路网关<br/>(13项共享行情去重 · server_time 校准 · 5s 心跳)"]
        NGINX["Nginx :8770 不可变静态层<br/>(/ui-assets/&lt;hash&gt;/ 原子切流与秒级回滚)"]
        CORE --> STREAM
        PUB --> STREAM
        STREAM --> NGINX
    end

    subgraph TUNNEL["私有加密隧道"]
        CF["Cloudflare Tunnel (QUIC)<br/>主通道 · 弱网自动重连"]
        SSH["SSH KeepAlive 隧道<br/>(--transport ssh 降级回退)"]
    end

    subgraph CLIENT["Windows 本机终端 (127.0.0.1:18765)"]
        QT["KSTEP WebEngine 桌面端<br/>(首页 / CTA / 多账户分析 / 明暗主题)"]
        LOCAL["独立本机工作台进程<br/>(CTA 回测 / 数据管理 / 冻结历史快照)"]
    end

    EX --> CORE
    EX --> PUB
    NGINX --> CF
    NGINX -.备选.-> SSH
    CF --> QT
    SSH -.备选.-> QT
```

---

## 快速开始

### 1. 环境准备（从零安装）

**基础要求**：
- **Python `3.10 ~ 3.12`**（推荐 Windows 10/11，支持标准 `venv` 或 Conda）
- **Node.js `18+`**（可选，仅在修改 `frontend/terminal-motion/` 动效源码或打包前端版本时需要）
- **`cloudflared`**（可选，使用 Cloudflare QUIC 隧道连接远端工作台时需要，可通过 `winget install Cloudflare.cloudflared` 安装；纯本地沙盒或 SSH 隧道无需安装）

**步骤一：创建并激活全新 Python 虚拟环境（任选其一）**

```powershell
# 方式 A：使用 Python 内置 venv（推荐）
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 方式 B：使用 Conda
conda create -n kstep python=3.10 -y
conda activate kstep
```

**步骤二：安装项目核心与桌面工作台依赖**

```powershell
python -m pip install --upgrade pip
python -m pip install -e ".[server,dev]"
python -m pip install PySide6 PySide6-Addons pyarrow requests python-dotenv websocket-client `
  vnpy==4.5.0 vnpy_ctastrategy==1.4.1 vnpy_ctabacktester==1.3.0 vnpy_datamanager==1.2.0 vnpy_paperaccount==1.0.6
```

**步骤三（可选）：安装前端动效开发依赖**

```powershell
npm --prefix frontend/terminal-motion install
```

> **提示**：完成上述步骤后，在已激活的虚拟环境中可直接运行 `python scripts/run_local_workbench.py` 启动本地合成行情沙盒体验完整界面；如需使用根目录双击脚本（[start_kstep.bat](start_kstep.bat) / [start_local_workbench.bat](start_local_workbench.bat)），将其中的 Python 路径指向你的 `.venv` 或 Conda 环境即可。

### 2. 三种启动方式

| 启动方式 | 入口 / 命令 | 适用场景 | 隔离特性 |
| --- | --- | --- | --- |
| **日常线上工作台** | 双击 [start_kstep.bat](start_kstep.bat)<br/>或 `.\start_kstep.bat` | 日常行情查看、交易下单、账户监控、CTA 管理与本机回测 / 数据管理 | 自动通过 **Cloudflare Tunnel (QUIC)** 连接远端工作台；关闭窗口不影响云端运行 |
| **本地测试沙盒** | 双击 [start_local_workbench.bat](start_local_workbench.bat)<br/>或 `.\start_local_workbench.bat` | 修改前后端源码后的本地安全验收 | 窗口标题带「本地测试」，自动登录，使用 `SYNTHETIC_OFFLINE` 合成行情与 `outputs/local-workbench/` 隔离账本，禁止读取实盘凭据 |
| **离线本机研究** | `.\start_kstep.bat --research-offline` | 断网环境下的本机回测与历史数据查看 | 跳过隧道初始化，直接使用本机 SQLite / Parquet 缓存 |

### 3. 常用自检与隧道命令

```powershell
# 本地沙盒启动自检（使用独立临时目录，输出 JSON 后自动退出）
.\start_local_workbench.bat --smoke-report outputs\local-workbench\smoke.json

# 检查桌面 Qt 环境（不弹出主界面）
.\start_kstep.bat --qt-smoke

# 手动维护或切换远程隧道模式（auto | cloudflared | ssh）
python scripts/run_quant_gui.py --transport auto --connect-only
python scripts/run_quant_gui.py --transport ssh --connect-only

# 运行前端交互、滑块动效、窗口入口与生产发布回归测试
python -m pytest tests/test_final_gui_entry.py tests/test_quantum_slider.py tests/test_terminal_interactions.py tests/test_frontend_production_release.py -q -p no:cacheprovider
```

---

## 零停机发布与运维

云端将**核心交易进程**、**WS 行情旁路**与**前端静态层**完全解耦，日常迭代不中断在途任务：

| 层级 | 运行方式 | 发布与保护原则 |
| --- | --- | --- |
| **托管交易核心** | 独立 Systemd 服务池 | 持有账户账本与运行态；前端与 WS 旁路发布期间**严禁重启** |
| **WS 行情旁路** | `quant-paper-stream.service` (`127.0.0.1:8767`) | FastAPI + WebSocket 推送与多币种公共行情汇聚，支持独立热升级 |
| **不可变前端层** | Nginx `127.0.0.1:8770` + `/opt/quant-frontend/current` | 版本哈希路径 `/ui-assets/<ver>/`，原子切换 symlink 实现零停机切流与回滚 |
| **加密接入隧道** | `quant-cloudflared.service` (`protocol: quic`) | 映射本机回环至 Cloudflare 边缘，主机无需暴露公网控制端口 |

### 前端构建、上线与回滚速查

```powershell
# 1. 如修改了 React / Motion 动效源码，先编译产出静态包
npm --prefix frontend/terminal-motion run typecheck
npm --prefix frontend/terminal-motion run build

# 2. 保护基线 -> 构建哈希版本 -> 上传暂存 -> 原子切流生效（零停机）
$folder = "outputs/frontend-rollout-$(Get-Date -Format yyyyMMdd)"
python scripts/deploy_quant_frontend.py prepare --folder $folder
$ver = (node frontend/workbench-release/release.mjs build "$folder/store" <候选静态源码目录> | ConvertFrom-Json).version
python scripts/deploy_quant_frontend.py stage --folder $folder --version $ver
python scripts/deploy_quant_frontend.py activate --folder $folder --version $ver

# 秒级回滚至上一稳定版本
python scripts/deploy_quant_frontend.py rollback --folder $folder
```

---

## 项目目录结构

```text
trade/
├── start_kstep.bat               # 统一桌面启动入口（线上工作台 / --research-offline）
├── start_local_workbench.bat     # 本地源码验收沙盒（合成行情 + 隔离账本）
├── src/                          # 核心源码（可插拔交易所网关、多账户保证金核心、WS 旁路、桌面壳、本机回测与数据引擎、web_terminal 静态资源）
├── frontend/
│   ├── terminal-motion/          # React 19 + TypeScript + Tailwind 4 + motion/react 12 动效源码
│   └── workbench-release/        # 前端不可变版本打包与本地网关工具
├── scripts/                      # 启动器、Cloudflare / SSH 隧道守护、数据同步与零停机部署脚本
├── deploy/quant/                 # Systemd 服务单元、Nginx 配置与 Cloudflare Tunnel 模板
├── docs/                         # 架构设计、运维手册、UI 动效验收与 README 视觉资产
└── tests/                        # WS 推送、保证金账本、本机回测、UI 动效与发布回归测试
```

---

## 风险提示

- 加密货币永续合约交易涉及高杠杆、资金费率、流动性滑点与强平风险；界面展示与历史回测结果均不构成任何收益承诺。
- 系统默认运行在模拟账户或只读视图，任何涉及真实资金的操作均须在独立验收、风控限额校验与人工二次确认后执行。
