# 模型一键切换（astrbot_plugin_model_switch）

> 也叫：切换模型、模型切换、主模型管理。

在 QQ 里一条命令切换 AstrBot 的全局主模型，并顺手把后台任务里写死的模型清成「跟随全局」。

- 不用重启，切完立即生效
- 改配置前自动备份，写完读回校验，失败全量回滚
- 能看出来哪些后台任务还在偷偷用旧模型

## 它解决什么问题

AstrBot 换主模型只改了对话链路，下面这些地方经常还写着旧模型：

- humanoid_core 情绪分析
- livingmemory 记忆
- autonomous_social 主动消息
- clonetts 语音识别
- 图片描述 / 长期记忆图片描述
- 「我会永远陪着你」的快速响应 / 复杂推理 / 创作 / 识图模型
- meme_manager、stealer、group_chat_plus、community_radar、memory_diary

本插件负责把它们统一成「跟随全局」，并在 `/切换主模型 状态` 里逐项体检。

## 安装

### 插件市场

AstrBot WebUI → 插件市场 → 搜索「模型一键切换」→ 安装。

### 手动

把本仓库整个目录放到 AstrBot 的 `data/plugins/` 下，目录名保持 `astrbot_plugin_model_switch`，然后重载插件。

## 命令

只有 `/切换主模型` 一个命令，其余都是它的子命令。

| 用法 | 作用 |
| --- | --- |
| `/切换主模型` 或 `/切换主模型 列表` | 列出可用对话模型：源名称 · 模型名、tool/图 支持、上下文长度、当前项 |
| `/切换主模型 6` | 按编号切换 |
| `/切换主模型 备用通道` | 按名称切换（源名称 / 模型名 / id 模糊匹配） |
| `/切换主模型 状态` | 体检：当前模型、备用模型、跟随/写死、图片描述策略、未启用插件 |
| `/切换主模型 跟随` | 清空所有后台任务里写死的模型，改为跟随全局 |
| `/切换主模型 测试` | 给当前模型真发一个 `ping`，验证通道可用 |
| `/切换主模型 备用` | 查看备用链：插件配置 / 运行中 / 可解析数量 |
| `/切换主模型 备用 2 3` | 按顺序设置备用模型（最多 3 个） |
| `/切换主模型 备用 自动` | 恢复自动推导 |
| `/切换主模型 备用 测试` | 逐个备用模型真发 `ping` |
| `/切换主模型 备用 生效` | 立即重建 pipeline，让新备用链生效 |

英文别名：`list` / `status` / `follow` / `test`。

> 只有主人可用（默认取 `admins_id`，可在插件配置里追加 `owner_ids`）。
> 注意别和 omnidraw 的 `/切换模型` 搞混。

## 备用模型

主模型请求失败时，AstrBot 会按 `fallback_provider_ids` 的顺序逐个尝试。本插件提供两种管理方式：

**留空 = 自动**（默认）

每次切换主模型时，插件自动从「现有备用里仍有效的 + 旧主模型」推导一份列表，最多 2 个。

**填了 = 固定**

配置页的「备用模型（按顺序尝试）」多选，或在 QQ 里用 `/切换主模型 备用 2 3` 设置。最多 3 个，顺序就是失败时的尝试顺序。

> 排查用：`/切换主模型 备用 调试` 会显示进程里实际扫描到的 pipeline stage 和备用列表来源。

> 备用链会被 AstrBot 在启动时拷进对话流水线，所以改完本身不会立即生效。
> 本插件在 `/切换主模型 备用 <编号>` 设置完成后会**自动重建 pipeline**，正常情况下这边一设完就生效。
> 如果自动重建失败，再走两条后路：WebUI 配置页点一次「保存」，或重启 AstrBot。
> 状态页会把「配置」和「运行中」两行并排显示，对不上时直接提示。

## 使用示例

> 下面都是示例数据，模型名和 id 仅用于演示。

### 1. 看看现在有哪些模型

```text
/切换主模型
```

```text
可用对话模型（4 个）：
1. 官方直连 · gpt-4o-mini     tool✓ 图✓  ctx 128K
2. 备用通道 · claude-sonnet   tool✓ 图✓  ctx 200K
3. 本地推理 · qwen3-32b       tool✓ 图✗  ctx 32K
4. 测试线路 · gpt-4o-mini     tool✓ 图✗  ctx 未知  ← 当前

⚠️ 以下模型的 id 前缀与 UI 里的源名称不一致（AstrBot 重命名源后不会改模型 id，切换仍按 id 生效）：
  · 测试线路 → id test-line/gpt-4o-mini
回复 /切换主模型 编号 切换；/切换主模型 状态 体检；/切换主模型 跟随 改为跟随主模型；/切换主模型 测试 真发最小请求
```

### 2. 按编号或名字切换

```text
/切换主模型 2
```

```text
✅ 已切换到 claude-sonnet
生效：全局（私聊+群聊）｜立即生效，无需重启

改动 4 项
· 主对话链（agent_runner + 运行时）
· 备用链（fallback_provider_ids）
· humanoid_core 情绪分析（跟随全局）
· autonomous_social 主动消息（跟随全局）

跳过 1 项
· embedding（专用模型，不动）

当前：claude-sonnet  tool✓ 图✓  ctx 200K
备用：官方直连 · gpt-4o-mini
```

也可以直接叫名字，源名称、模型名都认：

```text
/切换主模型 备用通道
/切换主模型 claude-sonnet
```

### 3. 切完检查有没有漏网的

```text
/切换主模型 状态
```

```text
📊 模型切换状态
当前全局：备用通道 · claude-sonnet（backup/claude-sonnet）
备用模型：官方直连 · gpt-4o-mini
跟随全局：3 项（仅启用插件的后台任务）
写死未跟随：0 项 ✅
图片描述：跟随主模型（主模型支持图片）
未启用：livingmemory（已清空，重新启用后跟随全局）
视觉备用：未配置
不可切换：embedding（openai_embedding）｜STT/TTS｜rerank｜omnidraw 出图模型（固定，提示词副脑跟随主模型）｜qq_tools 视频模型
最后切换：2026-01-01 12:00:00 · 管理员(100000000)
```

有漏网的就直接列出来，并给出修复命令：

```text
写死未跟随：2 项 ⚠️
  · humanoid_core 情绪分析=old-model（建议 /切换主模型 跟随）
  · meme_manager 语义=old-vendor/old-model（建议 /切换主模型 跟随）
```

### 4. 一次性清掉所有写死模型

适合刚装插件、或刚换过一批 provider 的时候：

```text
/切换主模型 跟随
```

```text
✅ 已改为跟随主模型

改动 5 项
· humanoid_core 情绪分析（跟随全局）
· livingmemory 记忆（跟随全局）
· autonomous_social 主动消息（跟随全局）
· clonetts 语音识别（跟随全局）
· 图片描述（跟随主模型）

当前：claude-sonnet  tool✓ 图✓  ctx 200K
备用：官方直连 · gpt-4o-mini
```

已经全空的话只会回一句「已经是跟随模式，无需改动」，不会白写文件。

### 5. 怀疑某个 provider 不通

```text
/切换主模型 测试
```

```text
✅ 测试成功：backup/claude-sonnet 返回 OK
```

失败时会带上异常类型，方便判断是 key 错了还是网络不通：

```text
❌ 测试失败：backup/claude-sonnet ConnectError: Connection error.
```

### 6. 设置和验证备用模型

```text
/切换主模型 备用
```

```text
🔁 备用链
插件配置：1. 官方直连 · gpt-4o-mini  2. 本地推理 · qwen3-32b
运行中：1. 测试线路 · gpt-4o-mini  ← 与配置不一致
可解析：2/2

用法：
  /切换主模型 备用 2 3     按顺序设为第 2、3 个模型
  /切换主模型 备用 自动    恢复自动推导
  /切换主模型 备用 测试    逐个真发 ping
```

按编号设置（编号取自 `/切换主模型` 列表）：

```text
/切换主模型 备用 2 3
```

```text
✅ 已设置备用链：
  1. 备用通道 · claude-sonnet
  2. 本地推理 · qwen3-32b

✅ 已实时生效（已重建 1 个 pipeline）
运行中备用链：1. 备用通道 · claude-sonnet  2. 本地推理 · qwen3-32b
```

如果自动重建失败（例如 AstrBot 版本差异），会退化成：

```text
⚠️ 已写入配置，但自动生效失败：找不到 AstrBotCoreLifecycle
请到 WebUI 配置页点一次保存，或重启 AstrBot
```

验证每个备用的 key / 网络 / 模型是否真的通：

```text
/切换主模型 备用 测试
```

```text
🧪 备用链测试
  1. 备用通道 · claude-sonnet  ✅ OK  1.2s
  2. 本地推理 · qwen3-32b  ❌ ConnectError: Connection error.
```

### 7. 在配置页切换（不用发消息）

WebUI → 插件 → 模型一键切换：

1. 在「一键切换主模型」下拉里选一个 provider
2. 点保存
3. 插件自动热切换，并把结果写回「当前主模型 / 配置体检」

配置页那几个信息字段每 2 分钟自动重算一次，所以你在 UI 里增删 provider 之后，不用再手动重载插件。

## 配置页

- **一键切换主模型**：下拉选 provider，保存即切换
- **当前主模型 / 备用模型 / 配置体检 / 最后切换**：只读信息，每 2 分钟自动重算，UI 增删 provider 后不需要重载插件
- **备用模型（按顺序尝试）**：主模型失败时按顺序切换的模型，留空=自动
- **视觉备用模型**：主模型不支持图片时，图片描述用哪个 provider
- **启用 / 额外主人**

## 切换时会改什么

只改模型相关字段，不动 embedding、STT/TTS、rerank、omnidraw 出图模型、qq_tools 视频模型。

具体会写这些配置：

- `cmd_config.json` → `agent_runner.config.model.provider_id`（主对话链）
- `cmd_config.json` → `agent_runner.config.model.fallback_provider_ids`（备用链，自动剔除已删除的 provider）
- `cmd_config.json` → `provider_settings.default_image_caption_provider_id`
- 各后台插件配置里的 provider 字段（含「我会永远陪着你」的 4 个模型字段）

`/切换主模型 跟随` 会把上述插件字段清空，回到 AstrBot 原生的「空值 = 跟随全局」。

## 已知限制

- AstrBot 在 UI 里重命名 provider 源时不会同步改模型 id，插件会在列表和状态里给出提示，但不会替你改 id
- 修改 `fallback_provider_ids` 后必须重启 AstrBot 才生效（AstrBot 启动时把列表拷进 pipeline，改配置不会重载）。插件会在状态页对比「配置 vs 运行中」并提示

## 更新日志

见 [CHANGELOG.md](CHANGELOG.md)

## 反馈

有问题欢迎在仓库的 Issues 里反馈。
