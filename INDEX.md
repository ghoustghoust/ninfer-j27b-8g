# 项目索引 / INDEX

> 8G 显存跑 Qwen3.5-27B 三元量化（Bonsai 2）的完整部署工程。
> 引擎与模型来源：[沈三殊 · 终极千问部署方案](https://www.bilibili.com/video/BV15VaD6EEQQ)。

## 入库内容（本仓库）

| 路径 | 说明 |
|---|---|
| `README.md` | 部署全案：配置、截图、鹈鹕测试成绩 |
| `j27b控制台.bat` | 唯一入口：启动 tkinter 监控台 |
| `ninfer-monitor.py` | 监控台主程序（tkinter，改造版）：档位切换/参数微调/实时吞吐/启动前清占卡进程与磁盘缓存/引擎早退自动切档 |
| `monitor/ninfer-monitor-original.py` | 社区原版备份（改造前的基线） |
| `configs/*.json` | 四个运行档位完整配方：`j27b-mtp`（日常 63 t/s）、`j27b-stable`（对照）、`j27b-heretic`（无审查）、`j27b-vision`（读图）；`_desc` 字段为中文用途说明 |
| `screenshots/*.png` | 监控台三页截图（README 引用） |
| `artifacts/pelican/` | 鹈鹕测试产物：动图 GIF ×2、静图 PNG ×1、源 SVG ×2、成绩 jsonl |
| `tools/pelican-test.py` | 鹈鹕/能力自动化测试脚本（走网关 8081，结果追加 logs/pelican-results.jsonl） |
| `tools/peek-ninfer.py` | .ninfer 制件头部元数据读取器（鉴定模型件身份） |
| `tools/take-screenshots.py` | 监控台截图驱动（PrintWindow，不抢前台） |
| `docs/工具调用与死循环-20261013.md` | 工具调用与死循环防治方案 |
| `docs/B站评论区_5060-5070部署情报.xlsx` | 同视频评论区 2,625 条抓取整理：132 条 5060/5070 部署情报、80 条含可采信数据 |
| `.gitignore` | 排除本地大件与隐私内容 |

## 仅本地（不入库）

| 路径 | 说明 | 不入库原因 |
|---|---|---|
| `models/models/` | 模型库：原版 ternary / heretic 无审查 / vision 视觉 三件（引擎目录经硬链接引用） | 权重 19 GB，版权归模型发布方 |
| `infer-27b-kv-stream-3arch-20261019-r3/` | 引擎包（三架构 sm86/sm89/sm120a + 网关 + launcher） | 编译产物 2 GB，从 UP 视频获取 |
| `ninfer-fusion-kvmem-main/` | 引擎上游源码快照 | 上游仓库已有 |
| `logs/` | 引擎/网关/DSH/测试日志 | 含本地运行痕迹与令牌 |
| `AGENTS.md` | 本机 AI 协作约定 | 个人配置 |

## 快速上手（本机）

1. 按上方致谢链接获取引擎包与模型件，放入 `models/models/`（引擎包 `model/` 目录建硬链接）；
2. 双击 `j27b控制台.bat` → 参数页选档位 → 启动引擎（约 2.5 分钟权重加载，网关自动跟上）；
3. DSH / Cherry Studio / Hermes 等 OpenAI 兼容客户端填 `http://127.0.0.1:8081/v1`，模型名 `j27b`。

## 档位速查

| 下拉选项 | 用途 |
|---|---|
| j27b-mtp | 日常主力：原版 27B + MTP 投机，63 t/s |
| j27b-stable | 稳定备用：无投机，33.5K 全精确池，排障对照 |
| j27b-vision | 读图版：发截图/图片提问（CPU 视觉塔） |
| j27b-heretic | 无审查版：敏感创作题材不拒绝 |
