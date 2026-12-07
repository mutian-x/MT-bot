# 穆天 · QQ 机器人

一个跑在 QQ 群里的**多系统轻度修仙 / Roguelike 文字游戏机器人**。约**53 个玩法插件**，覆盖养成、经济、战斗、副本、社交、图像生成与本地 AI 陪聊等。


---

## 目录

- [这是什么](#这是什么)
- [效果展示](#效果展示)
- [功能一览](#功能一览)
- [技术栈](#技术栈)
- [运行架构](#运行架构)
- [项目结构](#项目结构)
- [快速开始](#快速开始)
- [本地 AI 模型](#本地-ai-模型)
- [图片资源](#图片资源)
- [免责声明](#免责声明)
- [致谢](#致谢)
- [License](#license)

---

## 这是什么

这个项目想做的是一条**完整的成长曲线**：

玩家进群后签到、做任务、存钱、买装备、下副本、打世界 BOSS、和其他人对战，`铜币 / 金币 / 钻石` 三层货币互相咬合，装备强化有概率衰减，副本每层随机出路线，世界 BOSS 死后按概率连环刷新且属性翻倍。

设计上有几个刻意的取舍：

- **核心玩法不依赖第三方接口**：战斗结算、经济循环、数值成长全部在本地跑，不调任何外部游戏 API（收发消息当然还是要 QQ 网络）
- **图像本地生成**：卡片、证书、表情合成全部用 Pillow 在本地画，不依赖图床
- **隐私过滤**：检测到消息里像手机号 / 身份证 / 银行卡号的，只走本地模型，不外发
- **AI 是锦上添花，不是支柱**：AI 挂了，所有玩法照常运行

---

## 效果展示

<table>
  <tr>
    <td><img src="screenshots/01-menu.jpg" width="240"></td>
    <td><img src="screenshots/02-checkin.jpg" width="240"></td>
    <td><img src="screenshots/03-world-boss.jpg" width="240"></td>
  </tr>
  <tr>
    <td><img src="screenshots/04-lottery-fishing.jpg" width="240"></td>
    <td><img src="screenshots/05-init.jpg" width="240"></td>
    <td><img src="screenshots/06-clock.jpg" width="240"></td>
  </tr>
</table>

---

## 功能一览

| 类别 | 系统 |
|---|---|
| **成长** | 签到、任务、今日运势、修仙之路、五行天赋、等级经验 |
| **经济** | 背包、商店、增益商店、银行（含利率分层）、交易市场、排行榜 |
| **战斗** | 装备战力、强化装备、PVP 擂台、世界 BOSS（连环刷新）、副本天梯（无尽层数 + 随机路线 + 词条） |
| **养成** | 灵宠、百草灵田（种植）、钓鱼、收藏卡片 |
| **社交** | 成就、活动工具、趣味玩法、漂流瓶、语音、音乐、群管（受官方接口限制） |
| **表现** | 卡片渲染、证书生成、表情包、图片加密 |
| **AI** | 本地 Qwen 推理、人格陪聊、图片理解、群日报 |

完整玩法说明见 [`功能介绍.txt`](功能介绍.txt)。

---

## 技术栈

| 层 | 用了什么 |
|---|---|
| 语言 | Python 3.11+（推荐 3.13） |
| 通信 | QQ 官方机器人（`botpy` / QQ 开放平台）+ `websockets` 本地桥接、`aiohttp` |
| 存储 | SQLite（自建 `dbstore.py`，1000 行，带迁移和备份） |
| 图像 | `Pillow` + `numpy`（卡片、证书、GIF 合成） |
| 语音 | `edge-tts`（TTS 播报） |
| AI | 本地 **Qwen2.5-7B-Instruct GGUF**（CPU 可跑），可选云端兜底 |
| 生态 | 自带 AstrBot 桥接插件，把官方机器人事件翻译成 OneBot v11 交给主程序 |

---

## 运行架构

主程序不认识 QQ 开放平台，只认 OneBot v11 事件格式。所以整条链路是三层：

```
         QQ 群
           ↕
   QQ 官方机器人（QQ 开放平台，appid + secret）
           ↕
   AstrBot（qq_official 适配器，bot.py）
           ↕
   astrbot_plugin_qq_official_bridge   ← 桥接插件，WebSocket 客户端
           ↕
   ws://127.0.0.1:8080
           ↕
   bot.py                              ← WebSocket 服务端，监听本机
           ↕
   plugins/  （53 个玩法模块，全部逻辑在这里）
```

- **bot.py** 起一个 WebSocket 服务，监听 `127.0.0.1:8080`，按 OneBot v11 格式收发事件
- **桥接插件**运行在 AstrBot 里，作为客户端连上来：把官方机器人的群消息翻译成 OneBot 事件，再把主程序的接口调用翻译回官方接口
- 这样主程序与平台解耦——换接入方式（官方机器人 / 其它 OneBot 实现）时，玩法代码一行都不用改

> 官方接口有几个已知限制，桥接插件里都做了兜底：拿不到真实 QQ 号（用虚拟 ID + 头像跳过）、拿不到真实群身份（默认按 `member` 处理，管理员走白名单）、没有入群事件（靠 Q群管家 的欢迎消息间接识别）。

---

## 项目结构

```
.
├── bot.py                    # 主程序入口（2742 行）：WS 服务端(8080)、调度、AI 链路
├── dbstore.py                # 存储层（1002 行）：SQLite 封装、迁移、备份
├── qq_emoji.py               # QQ 小表情编码映射
├── plugins/                  # 53 个玩法模块
│   ├── __init__.py           # 插件注册
│   ├── admin.py              # 群管
│   ├── boss.py / boss_data.py        # 世界 BOSS
│   ├── dungeon.py / dungeon_data.py  # 副本天梯（Roguelike 核心）
│   ├── economy.py / bank.py / shop.py  # 经济三件套
│   ├── weapon.py / equip_data.py     # 装备与强化
│   ├── cultivation.py / talent.py / element.py  # 修仙成长
│   ├── pet.py / farm.py / fishing.py # 养成
│   ├── arena.py / pvp.py             # 对战
│   ├── cards/cards_render.py         # 卡面渲染（180KB）
│   ├── image_fx.py / image_sys.py    # 图像合成与加密
│   ├── ai_system.py / voice.py       # AI 与语音
│   └── ...                           # 成就/活动/节日/周报/图鉴等
├── astrbot_plugin_qq_official_bridge/  # AstrBot 桥接插件（WS 客户端，必需）
├── AI/                       # 本地模型推理服务
│   ├── app.py
│   ├── persona.txt           # AI 人格设定（示例）
│   └── requirements.txt
├── screenshots/              # 效果截图
├── 主人必看.txt              # 部署教程
├── 功能介绍.txt              # 玩法大全
├── requirements.txt
└── 启动.bat
```

---

## 快速开始

整体顺序是「**AstrBot → 官方机器人 → 桥接插件 → 主程序**」，四步：

**1. 装并启动 AstrBot**

装好 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 并启动，打开它的 WebUI（默认端口以官方文档为准）。

**2. 创建 QQ 官方机器人**

(这里不做说明)

**3. 装桥接插件**

把 `astrbot_plugin_qq_official_bridge/` 整个目录放进 AstrBot 的插件目录（`data/plugins/`），重启 AstrBot，在插件配置里确认 `bot_ws_url` 是 `ws://127.0.0.1:8080`。

**4. 启动主程序**

```bash
pip install -r requirements.txt
启动.bat            # 或 python bot.py
```

主程序会监听 `ws://127.0.0.1:8080`，桥接插件作为客户端连上来。**看到日志里出现 bridge 已连接，链路就通了。**

> 顺序不用太紧张：插件每 5 秒重连一次，主程序晚启动也能连上。
> 详细的配置项、群内初始化、备份与升级，见 [`主人必看.txt`](主人必看.txt)。

> 注意：这里**不含**运行数据（`data/`）、日志（`logs/`）、图片资源包和模型权重。首次运行会自动建库。

---

## 本地 AI 模型

默认走本地 GGUF，CPU 可跑：

1. 下载 `Qwen2.5-7B-Instruct` 的 Q4_K_M 量化（两个分片）
2. 放进 `AI/` 目录
3. `pip install -r AI/requirements.txt`

也可以完全关掉 AI，其它玩法不受影响。

---

## 图片资源

表情包、BOSS 立绘、卡面素材合计约 **175 MB**，不进仓库，放在 **Releases** 里单独下载。

> 素材中含同人二创图像，版权归原作者所有，本项目仅作学习交流使用。

---

## 免责声明

- 本项目通过 **QQ 开放平台官方机器人接口**接入，请遵守 [QQ 机器人平台](https://q.qq.com/) 的运营规范与内容审核要求
- 请勿用于骚扰、刷屏、群发广告等任何违规场景
- 官方接口存在能力限制：拿不到真实 QQ 号与群身份，群管功能（禁言/踢人）需在桥接插件里配置白名单 openid，详见 `_conf_schema.json`
- 仅供**学习交流**，请勿用于商业用途
- 仓库内不含任何真实用户数据、账号凭证或群信息

---

## 致谢

- QQ 开放平台 / [botpy](https://github.com/tencent-connect/botpy) —— 官方机器人接入
- [AstrBot](https://github.com/AstrBotDevs/AstrBot) —— 桥接插件运行环境
- [Qwen](https://github.com/QwenLM/Qwen) —— 本地语言模型

---

## License

[MIT](LICENSE)
