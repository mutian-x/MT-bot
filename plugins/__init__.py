# -*- coding: utf-8 -*-
"""插件包。

导入顺序 = 原 bot.py 中 zz 指令注册的先后顺序。
zc_command 是字典（无序），但 zz_command 是列表（先注册先匹配），
所以下面的顺序不能随意调整，否则重叠正则的匹配优先级会变。
"""

from plugins import games  # 游戏中心 / 猜数字 / 猜拳 / 摇骰子 / 21点 / 抽奖
from plugins import wiki  # 词条百科
from plugins import bottle  # 漂流瓶
from plugins import meta  # 菜单 / 使用说明 / 群介绍
from plugins import economy  # 银行 / 个人信息 / 排行榜 / 赠送 / 签到 / 今日运势
from plugins import shop  # 商店（常驻 + 今日特供）/ 背包 / 购买 / 市场
from plugins import admin  # 群管面板 / 开关 / 违禁词 / 黑白名单 / 禁言 / 改名 / 踢人 / 验证
from plugins import voice  # 语音中心
from plugins import weapon  # 武器与战力
from plugins import pvp  # PVP 擂台
from plugins import boss  # 世界 BOSS
from plugins import ops  # 群日报 / 操作日志 / 新人欢迎 / 投票报名
from plugins import chime  # 整点报时
from plugins import achievements  # 成就系统（放最后：新增 zz 不会抢已有匹配）
from plugins import bank  # 银行（定期存款 / 贷款 / 信用榜），依赖 shop + weapon
from plugins import buff  # 限时增益商店（金币消耗）
from plugins import collection  # 收藏卡（宝箱/抽奖掉落，集齐得称号）
from plugins import cultivation  # 修仙（境界/灵气/灵石/丹药），依赖 weapon
from plugins import vip  # VIP / 月卡（钻石会员）
from plugins import talent  # 天赋系统（依赖 weapon.level_of / equip_stats）
from plugins import fun  # 趣味玩法（偷取 / 群红包），依赖 games 奖池 + weapon 等级
from plugins import dungeon  # 副本 · 无尽天梯（依赖 weapon + boss）
from plugins import ai_system  # AI 系统面板 / 开关 / 小主人授权（不依赖 AI 文件夹）
from plugins import element  # 五行属性（10级解锁 / 50钻重选 / 克制伤害）
from plugins import activity  # 每日活跃（放在最后：不抢已有指令匹配）
from plugins import pet  # 灵宠系统（抽卡/升级/市场/PVE加成），依赖 pet_data
from plugins import sticker  # 随机收藏表情 / 新人欢迎表情（纯 zc 指令，不抢 zz 匹配）
from plugins import gallery  # 本地图库索引 / 选图 / 主题色（海报共用，无指令）
from plugins import farm  # 灵田系统（离线种植灵草换灵石）
from plugins import fishing  # 钓鱼系统（鱼竿/鱼饵/每日货架/天气）
from plugins import speed  # 速度差 → 先手 / 闪避 / 连击（无指令）
from plugins import weekly  # 周任务（20 条池子每周抽 4 条）
from plugins import meme  # 作图工厂（奖状底图 + 文字 + 章，本地 Pillow）
from plugins import image_sys  # 图片系统面板 / 二维码（作图工厂的入口）
from plugins import image_fx  # 图片特效（像素画/拼豆/字符画/素描/老照片/宫格切图/混淆图）


# ---- 跨插件依赖注入 ----
# 放在所有插件导入之后再做，避免提前 import 打乱上面的注册顺序。
_EQUIP_API = (
    "EQUIPMENT", "QUALITIES", "QUALITY_TAG", "SLOT_LIMITS", "TYPE_ICON",
    "BASE_POWER", "BASE_HP", "HP_PER_LEVEL", "BASE_CRIT", "BASE_CRIT_DMG", "CRIT_CAP",
    "WEAPONS", "power", "weapon_power", "equip_stats", "equip_effects", "level_of",
    "hp_now", "hp_max", "hp_set", "is_dead_today",
    "item_key", "split_key", "own_count", "owned_keys", "equipped_keys",
    "ensure_equip", "add_equipment", "remove_equipment",
    "add_weapon", "weapon_count",
    "STRENGTHEN_MAX", "STRENGTHEN_BASE", "STRENGTHEN_RATIO",
    "strengthen_cost", "upgrade_cost", "next_quality", "EFFECTS",
    "_key_label",
    "BREAKTHROUGH_MAX", "bt_level", "cap_of", "reforge_of",
    "move_extras", "_extra_map", "REVIVE_COST",
)
for _m in (shop, pvp, boss, economy, ops):
    for _n in _EQUIP_API:
        setattr(_m, _n, getattr(weapon, _n))
for _n in ("log_op", "log_here", "_op_ctx", "send_welcome"):
    setattr(admin, _n, getattr(ops, _n))
