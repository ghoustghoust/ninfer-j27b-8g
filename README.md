# Bonsai 2.5 27B（j27b）× ninfer KVMem 引擎 — RTX 5060 Ti 8G 本地部署全案

> 在 8GB 消费级显卡（RTX 5060 Ti）上稳定运行 Qwen3.5-27B 三元量化模型（Bonsai 2.5），
> 深度接入 DeepSeek Harness（DSH）作为日常 Agent，decode **40~65 tok/s**、稳定上下文 **32K**、
> 支持 MTP 投机、思考预算护栏、视觉读图；2.5 无审查件同时覆盖创作题材。

## 致谢

本项目的引擎与模型生态全部来自 UP 主 **沈三殊** 的开源发布：

**【终极千问部署方案 = ninfer + kvmem 首发！】**
<https://www.bilibili.com/video/BV15VaD6EEQQ?vd_source=e4ee8e5c7cbeb5b1478aaa0cb611d77b>

- `ninfer` 引擎（含 KVMem KV 分层/流式缺页拉回/按账让位）与 `Bonsai-2.5-27B-Uncensored.ninfer` 模型件均取自该视频简介与模型作者发布；
- 引擎本体为编译产物（约 2 GB，三架构 sm86/sm89/sm120a），**本仓库不含引擎与模型**，请从上述视频/仓库获取；
- 上游源码：<https://github.com/1314521gjy/ninfer-fusion-kvmem>

Bonsai 2.5 为 PTQ1_0 + 块 64 MTP + 视觉塔的单件制品；旧 Bonsai 2 三件已移除，本仓库只收录配置与工具。

## 硬件与成绩

| 项 | 本机 |
|---|---|
| GPU | NVIDIA GeForce RTX 5060 Ti **8 GB**（compute capability 12.0 → sm120a） |
| CPU / 内存 | Intel Core Ultra 5 225F / 32 GB DDR5 |
| 系统 | Windows 11（桌面独显直连，无核显分层） |
| decode | 日常 40~65 tok/s（MTP 投机档），无投机 30~40 tok/s |
| prefill | ~800~1000 tok/s（32K 档实测） |
| 上下文 | 32,768（2.5 在 8G 的稳定档；128K 可用但首字更慢） |
| 输出上限 | 16,384（思考与答案共享） |

## 运行档位（监控台一键切换）

| 档位 | 模型件 | KV 池 | KV 精度 | 投机 | 热窗口 | 适用 |
|---|---|---|---|---|---|---|
| **j27b-mtp**（日常） | Bonsai 2.5 无审查 | 11,264 tok（176 页） | rk2v4-e8 | **MTP draft-4 + ngram-15** | 32,768 | 速度优先，40~65 t/s |
| **j27b-stable**（对照） | Bonsai 2.5 无审查 | 11,264 tok（176 页） | rk2v4-e8 | 关 | 32,768 | 排障对照，30~40 t/s |
| **j27b-vision**（读图） | Bonsai 2.5（+视觉塔） | 11,264 tok（176 页） | rk2v4-e8 | MTP draft-4 | 32,768 | 发截图提问；视觉 overlay/128 |

### 关键参数（全部踩坑换来的）

```text
NINFER_KV_WINDOW=32768        # 热驻留窗口：必须 ≥ 客户端最大题面
NINFER_KV_RETRIEVE=8192
NINFER_HOST_PAGEABLE=1        # Windows 必需
NINFER_KV_REUSE_HOSTBACKED=1
NINFER_TERNARY_PTQ1_FAST=1    # PTQ1 快速内核：不开 decode 只有 1/3 速度（10 vs 32 t/s）

--kv-capacity 11264 --kv-dtype rk2v4-e8 --host-kv-mib 16384
--max-context 32768 --prefill-chunk 256 --max-concurrency 1
--spec mtp --draft-tokens 4 --mtp-attention-window 8
--default-max-tokens 16384
--default-thinking-budget 8192     # 思考封顶：没有它 xhigh 思考链会吃光全部输出预算
--no-cuda-graph --gdn-state-fp16 --device-state-slots 0   # 8G 卡省显存三件套（-850/-144/-75 MiB）
--auto-long-anchors --thorough-admission-search --max-shared-prefixes 0
```

DSH 侧适配器（`dsh-j27b-local`）：窗口报 **32,768**、单轮输出 **16,384**、走网关 **:8081**，
不直连引擎 ：8080（超池静默错）。

## 可操作界面

自研 tkinter 控制台（`j27b控制台.bat` 启动）：档位切换、参数微调（全字段中文提示）、
启动前自动清占卡进程与磁盘缓存、引擎早退自动询问切档、实时吞吐看板（数据来自引擎 request-log）。

**实时看板**（Bonsai 2.5 / 32K / MTP，GPU/CPU/引擎状态/请求级吞吐时间线）：

![实时看板](screenshots/1-dashboard.png)

**参数页**（模型库仅 Bonsai 2.5 单件，三档共用；下方参数可微调）：

![参数页](screenshots/2-param.png)

**一键测速页**（默认 32K 冒烟）：

![一键测速](screenshots/3-speed.png)

## Bonsai 2.5 实测（本机 32K 档）

| 场景 | 结果 |
|---|---|
| 短问答（约 1K 题面） | **63.7 tok/s** |
| 28K 长题面 | 39.8 tok/s，首字 33.5 s |
| 真实图片反推 | 基线 9.7 s / 57 tok/s；应用内 10.7 s / 52.8 tok/s |
| 编排 + 2 次词库工具调用 | 最终生成 59.9 tok/s |
| 视觉开启后的 2K 文本 | 45 tok/s |
| 启动 / 显存 | 权重约 8 s；运行约 7.6 GB |

旧 Bonsai 2 的鹈鹕测试产物保留在 `artifacts/pelican/`，仅供历史对照，主口径以 2.5 为准。

## 已知坑速查

| 症状 | 根因 | 处方 |
|---|---|---|
| 视觉启动失败 / 图片请求 429 | overlay 编码窗口要额外设备 KV | `--vision-residency overlay --vision-max-merged 128`，pool 用 11264；256 merged 在 8G 起不来 |
| 128K 首字分钟级、262K 不可用 | 8G 卡 + host 分页的物理上限 | 日常固定 32K；长文用 128K 并接受慢首字 |
| 超池后答案看着合理但错 | `NINFER_KV_RETRIEVE` 被显式设为 0 | 留空（自动检索预算），不要设 0 |
| xhigh 答案 0 字节 | 思考链吃光输出 | `--default-thinking-budget` 护栏 + 输出 16384 |
| 模型件路径不存在 | 旧 Bonsai 2 三件已移除 | 只放 `Bonsai-2.5-27B-Uncensored.ninfer`；监控台探测行会列库内件 |
| 引擎秒退/路径乱码 | 中文或错误路径 | 引擎、模型与日志路径保持 ASCII |
| 桌面占卡导致启动被拒 | 8G 余量仅几百 MiB | 关闭占显存程序；PromptHub 会自动降 pool 重试 |

## 目录索引

见 [INDEX.md](INDEX.md)。


## PromptHub 本地接入

同一套 NInfer + Bonsai 2.5 已内置到 PromptHub（`G:\program.prompt-forge`）：
文本/图片反推、知识包、系统提示、词库工具与 Skill 草稿均走本地 32K 引擎。

- 引擎：`G:\program.prompt-forge\local-engine\engines\sm120a\infer-serve.exe`
- 模型：`G:\program.prompt-forge\models\Bonsai-2.5-27B-Uncensored.ninfer`
- 配置：`%APPDATA%\PromptHub\config\local-llama.json`（32K / host KV 16384 / pool 11264 / vision overlay 128）

## License / 版权

- 引擎与模型版权归 **沈三殊**（ninfer-fusion-kvmem）所有，本仓库不含其编译产物与权重；
- `docs/工具调用与死循环-防治方案-20261013.md` 版权归原题库提供方；
- 其余脚本与文档按 MIT 发布。
