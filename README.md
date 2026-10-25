# Bonsai 27B（j27b）× ninfer KVMem 引擎 — RTX 5060 Ti 8G 本地部署全案

> 在 8GB 消费级显卡（RTX 5060 Ti）上稳定运行 Qwen3.5-27B 三元量化模型（Bonsai 2），
> 深度接入 DeepSeek Harness（DSH）作为日常 Agent，decode **38~63 tok/s**、逻辑上下文 **262K**、
> DSH 侧窗口 **200K**，支持 MTP 投机、思考预算护栏、视觉读图、无审查切换。

## 致谢

本项目的引擎与模型生态全部来自 UP 主 **沈三殊** 的开源发布：

**【终极千问部署方案 = ninfer + kvmem 首发！】**
<https://www.bilibili.com/video/BV15VaD6EEQQ?vd_source=e4ee8e5c7cbeb5b1478aaa0cb611d77b>

- `ninfer` 引擎（含 KVMem KV 分层/流式缺页拉回/按账让位）与 `bonsai2_27b_ternary_ptq1_native_mtp.ninfer` 模型件均取自该视频简介与其仓库；
- 引擎本体为编译产物（约 2 GB，三架构 sm86/sm89/sm120a），**本仓库不含引擎与模型**，请从上述视频/仓库获取；
- 上游源码：<https://github.com/1314521gjy/ninfer-fusion-kvmem>

模型二创件（heretic 无审查 / vision 视觉）来自社区基于同一架构的再量化，本仓库只收录配置与工具。

## 硬件与成绩

| 项 | 本机 |
|---|---|
| GPU | NVIDIA GeForce RTX 5060 Ti **8 GB**（compute capability 12.0 → sm120a） |
| CPU / 内存 | Intel Core Ultra 5 225F / 32 GB DDR5 |
| 系统 | Windows 11（桌面独显直连，无核显分层） |
| decode | 日常 38~51 tok/s（MTP 投机档），无投机 28~32 tok/s |
| prefill | ~780 tok/s（8.4K 题面实测） |
| 上下文 | 引擎逻辑 262,144；DSH 侧窗口 204,800 |
| 输出上限 | 65,536（思考与答案共享） |

## 运行档位（监控台一键切换）

| 档位 | 模型件 | KV 池 | KV 精度 | 投机 | 热窗口 | 适用 |
|---|---|---|---|---|---|---|
| **j27b-mtp**（日常） | bonsai2 原版 ternary | 29,440 tok（460 页） | rk2v4-e8 | **MTP draft-4 + ngram-15** | 28,672 | 速度优先，38~63 t/s |
| **j27b-stable**（对照） | bonsai2 原版 ternary | 33,536 tok（524 页） | rk4v4-e8 | 关 | 32,768 | 排障对照，28~32 t/s |
| **j27b-heretic**（无审查） | heretic-27b 微调件 | 同 mtp | rk2v4-e8 | MTP draft-4 | 28,672 | 敏感创作题材不拒绝 |
| **j27b-vision**（读图） | bonsai2 视觉件（+视觉塔） | 同 mtp | rk2v4-e8 | MTP draft-4 | 28,672 | 发截图提问；`--vision-residency cpu` |

### 关键参数（全部踩坑换来的）

```text
NINFER_KV_WINDOW=28672        # 热驻留窗口：必须 ≥ 客户端最大题面，上限=池页−12
NINFER_KV_RETRIEVE=8192
NINFER_HOST_PAGEABLE=1        # Windows 必需
NINFER_KV_REUSE_HOSTBACKED=1
NINFER_TERNARY_PTQ1_FAST=1    # PTQ1 快速内核：不开 decode 只有 1/3 速度（10 vs 32 t/s）

--kv-capacity 29440 --kv-dtype rk2v4-e8 --host-kv-mib 16384
--max-context 262144 --prefill-chunk 256 --max-concurrency 1
--spec mtp --draft-tokens 4 --mtp-attention-window 8
--default-max-tokens 65536
--default-thinking-budget 8192     # 思考封顶：没有它 xhigh 思考链会吃光全部输出预算
--no-cuda-graph --gdn-state-fp16 --device-state-slots 0   # 8G 卡省显存三件套（-850/-144/-75 MiB）
--auto-long-anchors --thorough-admission-search --max-shared-prefixes 0
```

DSH 侧适配器（`dsh-j27b-local`，本仓库 monitor 同级存放思路见 INDEX）：窗口报 **204,800**、
单轮输出 **16,384**、走网关 **:8081**（让位阶梯兜底），不直连引擎 ：8080（超池静默错）。

## 可操作界面

自研 tkinter 控制台（`j27b控制台.bat` 启动）：档位切换、参数微调（全字段中文提示）、
启动前自动清占卡进程与磁盘缓存、引擎早退自动询问切档、实时吞吐看板（数据来自引擎 request-log）。

**实时看板**（GPU/CPU/引擎状态/请求级吞吐时间线）：

![实时看板](screenshots/1-dashboard.png)

**参数页**（顶部为模型库中英对照速查，双击换件；下方全参数可微调）：

![参数页](screenshots/2-param.png)

**一键测速页**：

![一键测速](screenshots/3-speed.png)

## 鹈鹕测试（Generate an SVG of a pelican riding a bicycle）

经典 agent 压力测试：模型需理解生物特征、自行车结构并输出可运行的动效 SVG。

**MTP 速档 × medium（思考 5,134 tok，143 s，51.7 t/s）——用户 DSH 实跑，车轮/腿部带动效：**

![cycling](artifacts/pelican/pelican-cycling.gif)

**MTP 速档 × xhigh + 思考预算 8,192（思考 8,217 tok 封顶，217 s，50.3 t/s）——静态精修风：**

![xhigh](artifacts/pelican/pelican-xhigh-budget.png)

**MTP 速档 × medium 对照组（261 s 版本之前的 API 跑法，4 帧动效）：**

![medium](artifacts/pelican/pelican-medium.gif)

### 测试矩阵与两个关键发现

| 组 | 耗时 | decode | 思考 tok | 产出 |
|---|---|---|---|---|
| MTP × medium | 143 s | 51.7 | 5,134 | ✅ SVG 完整（48 元素，带动效） |
| MTP × xhigh（输出 16K） | 348 s | 47.9 | **16,384 吃光** | ❌ 答案 0 字节 |
| MTP × xhigh（输出 65K） | 25 min | 42.5 | **65,536 吃光** | ❌ 答案 0 字节 |
| stable × medium | 261 s | 27.7 | 5,400 | ✅ SVG 完整 |
| stable × xhigh | 601 s | 27.3 | **16,384 吃光** | ❌ 答案 0 字节 |
| **MTP × xhigh + 思考预算** | **217 s** | **50.3** | 8,217（封顶） | ✅ SVG 完整（61 元素） |

1. **xhigh 思考链不收敛**：不给思考预算时 65K 输出也能被思考全部吃光（与档位无关），
   `--default-thinking-budget 8192` 是必需护栏；
2. **8K 池扛住 40K+ 深思考**：引擎日志 `span=630 resident=120` 证明缺页拉回正常工作，
   全程无崩溃无静默错，代价是深上下文时换页使 decode 降至 ~16 t/s。

## 已知坑速查（详见 docs/）

| 症状 | 根因 | 处方 |
|---|---|---|
| 模型答"收到空消息" | KV 池过小触发网关分段摘要 | 池 ≥29,440（DSH 固定开销 ~6.3K） |
| 读取本地引擎流失败 terminated | 思考预算=输出预算死锁 / 窗口<题面换页慢 | 输出 16,384 + WINDOW 拉满 |
| xhigh 答案 0 字节 | 思考链吃光输出 | `--default-thinking-budget` |
| 项目悄悄膨胀上百 GB | 磁盘 KV 层按件累积 | 已移除该层；启动器自动清残留 |
| 引擎秒退日志空白 | 模型件路径不存在 | 监控台探测行会列库内可选项 |

## 目录索引

见 [INDEX.md](INDEX.md)。

## License / 版权

- 引擎与模型版权归 **沈三殊**（ninfer-fusion-kvmem）所有，本仓库不含其编译产物与权重；
- `docs/工具调用与死循环-防治方案-20261013.md` 版权归原题库提供方；
- 其余脚本与文档按 MIT 发布。
