# 项目索引 / INDEX

> 8G 显存跑 Qwen3.5-27B 三元量化（Bonsai 2.5）的完整部署工程。
> 引擎与模型来源：[沈三殊 · 终极千问部署方案](https://www.bilibili.com/video/BV15VaD6EEQQ)。

## 入库内容（本仓库）

| 路径 | 说明 |
|---|---|
| `README.md` | 部署全案：配置、截图、鹈鹕测试成绩 |
| `j27b控制台.bat` | 唯一入口：启动 tkinter 监控台 |
| `ninfer-monitor.py` | 监控台主程序（tkinter，改造版）：档位切换/参数微调/实时吞吐/启动前清占卡进程与磁盘缓存 |
| `monitor/ninfer-monitor-original.py` | 社区原版备份（改造前的基线） |
| `configs/*.json` | 三个运行档位：`j27b-mtp`（日常）、`j27b-stable`（对照）、`j27b-vision`（读图）；统一使用 Bonsai 2.5 件 |
| `screenshots/*.png` | 监控台三页截图（README 引用） |
| `artifacts/pelican/` | 鹈鹕测试产物：动图 GIF ×2、静图 PNG ×1、源 SVG ×2、成绩 jsonl |
| `tools/pelican-test.py` | 鹈鹕/能力自动化测试脚本（走网关 8081） |
| `tools/peek-ninfer.py` | .ninfer 制件头部元数据读取器 |
| `tools/take-screenshots.py` | 监控台截图驱动（PrintWindow，不抢前台） |
| `.gitignore` | 排除本地大件与隐私内容 |

## 仅本地（不入库）

| 路径 | 说明 |
|---|---|
| `models/models/` | `Bonsai-2.5-27B-Uncensored.ninfer`（PTQ1 + 块 64 MTP + 视觉塔，约 6.4 GB） |
| `infer-27b-kv-stream-3arch-20261019-r3/` | NInfer 引擎包（sm86/sm89/sm120a + runtime + gateway） |
| `ninfer-fusion-kvmem-main/` | 引擎上游源码快照 |
| `logs/` | 引擎/网关/测试日志 |

## 快速上手（本机）

1. 引擎包放在 `infer-27b-kv-stream-3arch-20261019-r3/`，模型件放在 `models/models/Bonsai-2.5-27B-Uncensored.ninfer`；
2. 双击 `j27b控制台.bat` → 选档位 → 启动引擎（32K 档约数秒加载，网关自动跟上）；
3. OpenAI 兼容客户端填 `http://127.0.0.1:8081/v1`，模型名 `j27b`。

## 档位速查（Bonsai 2.5）

| 下拉选项 | 用途 |
|---|---|
| j27b-mtp | 日常主力：32K、MTP 投机，40~65 t/s |
| j27b-stable | 稳定对照：同模型、关闭投机，便于排障 |
| j27b-vision | 读图版：视觉 overlay（128 merged），可发截图/图片 |

## PromptHub 集成（NInfer + 27B，2026-11-27）

| 项 | 路径/值 |
|---|---|
| 应用 | `G:\program\3.prompt-forge` |
| 引擎 | `G:\program\3.prompt-forge\local-engine\engines\sm120a\infer-serve.exe`（`local-engine\runtime\` 为其 DLL） |
| 模型 | `G:\program\3.prompt-forge\models\Bonsai-2.5-27B-Uncensored.ninfer` |
| 配置 | `%APPDATA%\PromptHub\config\local-llama.json` |
| 默认 | 32K、host KV 16384、pool 11264、`rk2v4-e8`、视觉 overlay/128、MTP |
| 说明 | 旧 9B GGUF 与 llama.cpp 配置已移除；外部 `D:\tools\llama.cpp` 未动 |
