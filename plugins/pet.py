# -*- coding: utf-8 -*-
"""灵宠系统：面板 / 灵宠池 / 抽卡 / 保底 / 升级 / 出战斗出售·放生

核心规则：
- 可拥有多只灵宠：1 只出战、1 只携带，其余进灵宠仓库（上限 20）
- 抽到的灵宠：出战位空着就直接出战，否则进仓库
- 仓库满了就不让再抽卡 / 十连 / 撤回市场灵宠，避免自动转灵髓的损失
- 灵宠令 5 钻/张，常驻原价不限购（特惠商店打折时才限购）；单抽 1 张，十连 9 张
- 单抽出灵宠基础 1/12（今日好运最多 +3.3 个百分点），其余出物资；灵宠内部 C50/B30/A15/S4/SS0.8/SSS0.2
- 小保底：每账号一次，前 10 抽必出一只 A+（A/S/SS/SSS）；提前出即消耗
- 大保底：每人每周一次，100 抽内必出 S+（S80/SS15/SSS5）；提前出 S+ 即消耗
- 每周随机挂一只 S+ 灵宠，同稀有度内权重翻倍；大保底 55% 出本周 UP
- 升级：灵宠粮换经验；灵石=下品/中品/上品（可指定数量）
- 突破：消耗灵髓提升等级上限（20/40/60/80/100），重复灵宠转灵髓
- 灵石经验严格按合成比例对等：下品50，中品5000，上品500000
"""
import asyncio
import random

import bot
from bot import (user_data, save_data, init_user,
                 today_str, _t, logger)
from bot import zc_command, zz_command, group_config
from qq_emoji import e as qq_e, title as qq_t, footer as qq_f  # QQ 小表情符号（面板装饰）
from plugins.apis import get_pet_image
from plugins.pet_data import (
    RARITIES, RARITY_LABEL, RARITY_COLOR, S_PLUS,
    PET_POOL, ELEMENT_EMOJI,
    exp_needed, PET_FOOD_EXP, STONE_EXP,
    PET_LEVEL_CAPS, PET_BREAK_COST,
    PET_MAX_LEVEL, ACTIVE_UNLOCK_LEVEL,
    pick_rarity, pick_pet, pick_small_pity_rarity,
    make_pet, passive_desc, active_desc, pet_stats_of,
    passive_value, pet_passive_of,
)

PET_TOKEN_COST = 5          # 灵宠令单价（钻石），常驻原价、不限购；特惠商店偶尔打折
SINGLE_DRAW_TOKEN = 1       # 单抽消耗
TEN_DRAW_TOKEN = 9          # 十连消耗
PET_DROP_RATE = 1 / 12      # 单抽出灵宠基础概率（平均约 12 抽一只）
BIG_PITY_DRAWS = 100        # 大保底 100 抽
BIG_PITY_UP_RATE = 0.55     # 大保底出 UP 的概率
PET_WAREHOUSE_MAX = 20      # 灵宠仓库上限；满了再抽到的自动转灵髓

# 灵宠主动技解锁条件：**玩家境界**（不是灵宠等级）
# S 级 → 炼气九层（境 9）
# SS 级 → 筑基（境 10）
# SSS 级 → 金丹（境 11）
ACTIVE_UNLOCK_REALM = {
    "S": 9,        # 炼气九层
    "S+": 9,
    "SS": 10,      # 筑基
    "SS+": 10,
    "SSS": 11,     # 金丹
}
ACTIVE_UNLOCK_REALM_DEFAULT = 10   # 没配置的稀有度默认需要筑基

# ============ 下线灵宠迁移 ============
# 这些灵宠已从卡池移除；玩家存档里若还留有，每只补偿 50 灵宠令后清除
DELETED_PETS = {
    "像素使魔", "深渊歌姬", "血狱修罗", "天穹之光", "时之魔女",
    "大道之子", "终焉之诗", "零之女神", "万刃剑姬", "星海造物主",
}
DELETED_PET_COMPENSATION = 50  # 每只被删灵宠补偿的灵宠令数量


def migrate_deleted_pets():
    """启动时执行：清理已下线灵宠并补偿灵宠令"""
    if not user_data:
        return
    changed_users = 0
    total_comp = 0
    for users in user_data.values():
        if not isinstance(users, dict):
            continue
        for user in users.values():
            if not isinstance(user, dict):
                continue
            comp = 0
            pet = user.get("灵宠")
            if isinstance(pet, dict) and pet.get("名称") in DELETED_PETS:
                user.pop("灵宠", None)
                if user.get("携带灵宠") is pet:
                    user["携带灵宠"] = None
                    user["携带来源"] = ""
                comp += 1
            carry = user.get("携带灵宠")
            if isinstance(carry, dict) and carry.get("名称") in DELETED_PETS:
                user.pop("携带灵宠", None)
                user["携带来源"] = ""
                comp += 1
            wh = user.get("灵宠仓库")
            if isinstance(wh, list):
                kept = [p for p in wh
                        if not (isinstance(p, dict) and p.get("名称") in DELETED_PETS)]
                if len(kept) != len(wh):
                    comp += len(wh) - len(kept)
                    user["灵宠仓库"] = kept
                    if not user.get("灵宠") and kept:
                        user["灵宠"] = kept.pop(0)
            if comp:
                user["灵宠令"] = int(user.get("灵宠令", 0)) + comp * DELETED_PET_COMPENSATION
                total_comp += comp
                changed_users += 1
    if changed_users:
        save_data(user_data)
        logger.info(f"[灵宠迁移] 清理 {changed_users} 名玩家的下线灵宠，"
                    f"共补偿 {total_comp * DELETED_PET_COMPENSATION} 灵宠令")


from plugins.pet_data import PET_PULL_QUIPS  # noqa: F401  出金话术已并入 pet_data

def _pull_quip(rarity):
    """按稀有度随机挑一句出金话术"""
    pool = PET_PULL_QUIPS.get(rarity) or PET_PULL_QUIPS["C"]
    return random.choice(pool)


def _poem_line():
    """随机一句仙侠诗词（外部 API，失败返回空串）"""
    try:
        from plugins import apis
        data = apis.get_poem()
        if data:
            return f"\n📜「{data['content']}」—— {data.get('author', '')}"
    except Exception:
        pass
    return ""


def _passive_line(pet):
    """被动展示：当前等级数值"""
    name, cur = pet_passive_of(pet)
    return f"{name}（{passive_desc(name, cur)}）"


# ============ 今日运势加成 ============
def _fortune_rate(user):
    """出灵宠概率：基础 1/12，今日好运最多 +3.3 个百分点（运气值 +20）

    返回 (实际概率, 加成值)
    """
    luck = 0
    if user.get("今日运势日期") == today_str():
        f = user.get("今日运势") or {}
        try:
            luck = int(f.get("运气值", 0) or 0)
        except (TypeError, ValueError):
            luck = 0
    bonus = max(0, luck) / 300.0
    return PET_DROP_RATE + bonus, bonus


def _luck_line(user):
    """抽卡结果里的运势加成提示（无加成返回空串）"""
    _, bonus = _fortune_rate(user)
    if bonus <= 0:
        return ""
    return f"\n🍀 今日运势加成：出灵宠概率 +{bonus * 100:.0f}%"


def _pity_line(user):
    """抽卡结果里的提示：只报还剩多少抽必出

    小保底没用完就报小保底，用完了就报大保底；两者都用完则不再提示
    """
    if not user.get("灵宠小保底"):
        left = max(1, 10 - int(user.get("灵宠抽卡数", 0)))
        return f"\n🎯 还有 {left} 抽必出 A+"
    if not user.get("灵宠大保底"):
        left = max(1, BIG_PITY_DRAWS - int(user.get("灵宠周抽卡数", 0)))
        return f"\n🎯 本周还有 {left} 抽出金"
    return ""


def _next_draw_line():
    """抽卡结果后的下一抽提示"""
    return "\n💡 单抽【抽灵宠】　十连【灵宠十连】（9 张令/10 抽）"


# ============ 每周 UP 灵宠 ============
def _week_key():
    from datetime import date
    d = date.today()
    return str(d.fromordinal(d.toordinal() - d.weekday()))


def weekly_up_pet(group_key):
    """获取本周 UP 灵宠（S+），按周刷新"""
    cfg = group_config.setdefault(str(group_key), {})
    wk = _week_key()
    up = cfg.get("灵宠UP")
    if not isinstance(up, dict) or up.get("周") != wk:
        pool = []
        for r in ("S", "SS", "SSS"):
            for name, elem in PET_POOL[r]:
                pool.append((name, r, elem))
        name, rarity, elem = random.choice(pool)
        up = {"周": wk, "名称": name, "稀有度": rarity, "五行": elem}
        cfg["灵宠UP"] = up
    return up


# ============ 灵宠数据初始化 ============
def _ensure_pet_fields(user):
    for k in ("灵宠", "灵宠放生待确认", "灵宠粮", "灵髓", "灵宠令",
              "灵宠抽卡数", "灵宠小保底", "灵宠周抽卡数",
              "灵宠大保底", "灵宠大保底周", "灵宠令购买日", "灵宠仓库", "携带灵宠"):
        if k not in user:
            if k in ("灵宠", "灵宠放生待确认", "携带灵宠"):
                user[k] = None
            elif k == "灵宠仓库":
                user[k] = []
            elif k in ("灵宠小保底", "灵宠大保底"):
                user[k] = False
            else:
                user[k] = 0
    # 周大保底跨周重置
    wk = _week_key()
    if user.get("灵宠大保底周") != wk:
        user["灵宠大保底周"] = wk
        user["灵宠大保底"] = False
        user["灵宠周抽卡数"] = 0


# ============ 锁定：待选灵宠未处理 ============
def _pet_lock_check(ctx, user):
    """若有待定价灵宠，返回提示；否则返回 None"""
    if user.get("灵宠待售"):
        return [{"type": "at", "data": {"qq": str(ctx.user_id)}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 你有一只灵宠正在待定价\n"
                    "发【灵宠定价 价格】上架，或发【取消灵宠出售】撤回")}}]
    return None


# ============ 灵宠系统概览（发「灵宠」或「灵宠系统」） ============
@zc_command("灵宠", "灵宠系统")
async def pet_overview(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    lock = _pet_lock_check(ctx, user)
    if lock:
        return lock
    up = weekly_up_pet(group_key)
    pet = user.get("灵宠")
    lines = [
        qq_t("灵宠系统"),
        f"♡ 昵称：{ctx.nickname}",
        "",
        "♪ " + qq_e("猫爪泡水") + "本周 UP",
    ]
    if up:
        rc = RARITY_COLOR.get(up["稀有度"], "")
        elem = ELEMENT_EMOJI.get(up["五行"], "")
        lines.append(f"  {rc}【{RARITY_LABEL[up['稀有度']]}·{up['稀有度']}】"
                     f"{elem}{up['五行']} {up['名称']}")
        lines.append("  · 同稀有度内权重翻倍，大保底 55% 出 UP")
    else:
        lines.append("  本周暂无 UP")
    lines += ["", "♪ " + qq_e("小猫爪") + "我的灵宠"]
    wh = _pet_warehouse(user)
    if pet:
        lines.append(f"{pet['名称']} Lv.{pet['等级']}(已出战)")
    carry = user.get("携带灵宠")
    if isinstance(carry, dict):
        lines.append(f"{carry.get('名称')}Lv.{carry.get('等级', 1)}(已携带)")
    if not pet and not isinstance(carry, dict):
        lines.append("  暂无灵宠，发【抽灵宠】去抽一只")
    lines.append(f"=>当前仓库：{len(wh)} 只")
    lines += [
        "",
        "♪ " + qq_e("姜饼人") + "系统说明",
        "  · 可拥有多只灵宠，同时只有 1 只出战",
        "  · 抽到多只会自动进【灵宠仓库】",
        "  · 出战位：副本里会跟着你追击（亲密越高越狠）",
        "  · 携带位：给副本/钓鱼/种地加成，亲密越高越多",
        "",
        qq_f(),
        "💡 抽灵宠 / 灵宠十连（需灵宠令）",
        f"💡 购买灵宠令<数量>({PET_TOKEN_COST}钻石/张)",
        "💡 灵宠池｜我的灵宠/查看灵宠",
        "💡 灵宠仓库｜灵宠升级 / 灵宠突破",
        "💡灵宠出战<序号>|携带<序号>",
        "💡灵宠放生<序号/品质>",
        "💡灵宠升级 <携带/序号><下品灵石/灵髓><数量>",
    ]
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]
    # 本周 UP 和我的灵宠合到一张图里，不再按行插图
    gallery = await _pet_gallery_seg([up, pet], "本周 UP ｜ 我的灵宠")
    if gallery:
        segs.append(gallery)
    return segs


# ============ 灵宠面板 ============
@zc_command("我的灵宠", "查看灵宠", "灵宠面板")
async def pet_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    lock = _pet_lock_check(ctx, user)
    if lock:
        return lock
    pet = user.get("灵宠")
    lines = [qq_t("我的灵宠"), ""]
    for tag, key in (("出战", "灵宠"), ("携带", "携带灵宠")):
        p = user.get(key)
        if not isinstance(p, dict):
            how = "灵宠出战 序号" if tag == "出战" else "携带 序号"
            lines += [f"{tag}：空着（发【{how}】选一只）", ""]
            continue
        rc = RARITY_COLOR.get(p["稀有度"], "")
        rl = RARITY_LABEL.get(p["稀有度"], "")
        elem = ELEMENT_EMOJI.get(p["五行"], "")
        lv = int(p.get("等级", 1))
        cap = _pet_level_cap(p)
        stats = "，".join(f"{k}+{v}" for k, v in pet_stats_of(p).items()) or "效果型（无属性加成）"
        passive, pval = pet_passive_of(p)
        active = p.get("主动", "")
        a_effect = p.get("主动效果", active)
        a_status = ("✅" + active_desc(a_effect, lv)) if _can_unlock_active(user, p) \
            else f"🔒{_active_unlock_label(p)} 解锁"
        lines.append(f"{rc}【{rl}】{p['名称']} ({'已出战' if tag == '出战' else '已携带'})")
        lines.append(f"{elem}{p['五行']}等级：Lv.{lv}｜上限 Lv.{cap}")
        bond = pet_bond(p)
        if tag == "携带":
            lines.append(f"💗 亲密：{bond}/{PET_BOND_MAX}"
                         f"（其他系统 +{pet_carry_bonus(user) * 100:.1f}%）")
        else:
            lines.append(f"💗 亲密：{bond}/{PET_BOND_MAX}")
        lines.append(f"属性：{stats}")
        lines.append(f"被动：{passive}（{passive_desc(passive, pval)}）")
        lines.append(f"主动：{active}（{a_status}）")
        lines.append("")
    lines += [
        f"🎴 灵宠令：{int(user.get('灵宠令', 0))} 张",
        f"🍖 灵宠粮：{int(user.get('灵宠粮', 0))}",
        f"💠 灵髓：{int(user.get('灵髓', 0))}",
        "",
        qq_f(),
        "💡 灵宠升级/灵宠突破:默认出战位",
        "💡灵宠升级 <携带/序号><下品灵石/灵髓><数量>",
        "💡 灵宠仓库",
        "💡 灵宠池：查看本周 UP 详情",
    ]
    # 收集插图位置：(行索引, 图片段)
    inserts = []
    if pet or isinstance(user.get("携带灵宠"), dict):
        pair_img = await _pet_pair_seg(user)
        if pair_img:
            inserts.append((1, pair_img))   # pet_detail 第二行是灵宠名字
    inserts.sort(key=lambda x: x[0])
    segs = [{"type": "at", "data": {"qq": user_key}}]
    if not inserts:
        segs.append({"type": "text", "data": {"text": "\n".join(lines)}})
        return segs
    cursor = 0
    for idx, img in inserts:
        if idx >= cursor:
            segs.append({"type": "text", "data": {"text": "\n".join(lines[cursor:idx + 1])}})
            segs.append(img)
            cursor = idx + 1
    if cursor < len(lines):
        segs.append({"type": "text", "data": {"text": "\n".join(lines[cursor:])}})
    return segs


# ============ 灵宠仓库 ============
@zc_command("灵宠仓库", "灵宠背包")
async def pet_warehouse_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    wh = _pet_warehouse(user)
    free = _pet_warehouse_free(user)
    if free <= 0:
        reminder = (f"⛔ 仓库已满（{PET_WAREHOUSE_MAX}/{PET_WAREHOUSE_MAX}）："
                    "抽灵宠/十连/市场撤回都会被拦下，先放生或出售")
    elif free <= 2:
        reminder = (f"⚠️ 仓库快满了（剩 {free} 个空位）："
                    "满仓后抽卡与市场撤回会被拦下，建议先清理")
    else:
        reminder = f"📦 仓库容量 {PET_WAREHOUSE_MAX} 只，满了就不能再抽卡/撤回市场灵宠"
    footer = (qq_f()
              + "💡 灵宠出战 序号：切换为出战灵宠（打BOSS时会帮你追击）\n"
              + "💡 携带 <序号>：选一只随身（副本/钓鱼/种地加成）|取消携带\n"
              + "💡 灵宠放生 <序号/品质>：返还灵髓/粮｜灵宠出售 序号：挂市场\n"
              + reminder)
    if not wh:
        lines = [qq_t("灵宠仓库"), f"共 0/{PET_WAREHOUSE_MAX} 只", "",
                 "仓库空空的，发【灵宠】或【灵宠十连】可获得灵宠", footer]
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n".join(lines)}}]
    show = wh[:10]
    lines = [qq_t("灵宠仓库"), f"共 {len(wh)}/{PET_WAREHOUSE_MAX} 只"]
    for idx, p in enumerate(show, 1):
        rc = RARITY_COLOR.get(p["稀有度"], "")
        rl = RARITY_LABEL.get(p["稀有度"], "")
        elem = ELEMENT_EMOJI.get(p["五行"], "")
        lines.append(f"{idx}. {rc}【{rl}·{p['稀有度']}】{elem}{p['五行']} "
                     f"{p['名称']} Lv.{p.get('等级', 1)}")
        lines.append(f"   被动：{_passive_line(p)}")
    if len(wh) > 10:
        lines.append(f"…… 还有 {len(wh) - 10} 只未显示")
    lines.append(footer)
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]
    gallery = await _pet_gallery_seg(show, f"灵宠仓库 {len(wh)}/{PET_WAREHOUSE_MAX}")
    if gallery:
        segs.append(gallery)
    return segs


@zz_command(r"^灵宠出战\s*(\d+)$")
async def pet_deploy(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    wh = _pet_warehouse(user)
    if not wh:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n📦 灵宠仓库是空的，没有可以出战的灵宠"}}]
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(wh):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n序号超出范围（当前仓库共 {len(wh)} 只）"}}]
    target = wh[idx - 1]
    cur = user.get("灵宠")
    if cur:
        wh[idx - 1] = cur        # 互换：旧出战放回仓库原位置
        if user.get("携带灵宠") is cur:
            # 携带位引用的就是这只旧出战，现在它进仓库了，取消携带时要按仓库来源归还
            user["携带来源"] = "仓库"
    else:
        wh.pop(idx - 1)
    user["灵宠"] = target
    save_data(user_data)
    rc = RARITY_COLOR.get(target["稀有度"], "")
    elem = ELEMENT_EMOJI.get(target["五行"], "")
    tail = f"\n旧出战灵宠已放回仓库" if cur else ""
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 出战灵宠已切换为：{rc}【{RARITY_LABEL[target['稀有度']]}】"
                f"{elem}{target['五行']} {target['名称']} Lv.{target.get('等级', 1)}{tail}\n"
                f"💡 灵宠：查看详情｜灵宠仓库：查看仓库")}}]
    img = await _pet_image_seg(target)
    if img:
        segs.append(img)
    return segs


@zz_command(r"^灵宠放生\s*(\d+)$")
async def pet_release_warehouse(ctx):
    """放生灵宠仓库里指定序号的灵宠，返还灵髓 + 一半已投入灵宠粮"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    wh = _pet_warehouse(user)
    if not wh:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n📦 灵宠仓库是空的，没有可以放生的灵宠"}}]
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(wh):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n序号超出范围（当前仓库共 {len(wh)} 只）"}}]
    pet = wh.pop(idx - 1)
    ess = _pet_to_essence(pet)
    food_back = _invested_food(pet) // 2
    user["灵髓"] = int(user.get("灵髓", 0)) + ess
    user["灵宠粮"] = int(user.get("灵宠粮", 0)) + food_back
    save_data(user_data)
    rc = RARITY_COLOR.get(pet["稀有度"], "")
    return (f"🕊️ 已放生 {rc}【{RARITY_LABEL[pet['稀有度']]}】{pet['名称']}\n"
            f"获得：灵髓 ×{ess}，灵宠粮 ×{food_back}\n"
            f"📦 仓库剩余 {len(wh)}/{PET_WAREHOUSE_MAX} 只")


# 品质别名：中英文都收（普通/优秀/稀有/史诗/传说/神话 与 C/B/A/S/SS/SSS）
_RARITY_ALIAS = {label: code for code, label in RARITY_LABEL.items()}
_RARITY_ALIAS.update({code: code for code in RARITIES})


@zz_command(r"^(?:灵宠放生|放生灵宠)\s*(普通|优秀|稀有|史诗|传说|神话|[A-Za-z]{1,3})\s*$")
async def pet_release_by_rarity(ctx):
    """按品质一键放生灵宠仓库里同品质的灵宠，返还灵髓 + 一半已投入灵宠粮"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    raw = ctx.match.group(1)
    rarity = _RARITY_ALIAS.get(raw) or _RARITY_ALIAS.get(raw.upper())
    if not rarity:
        return (f"❓ 不认识的品质：{raw}\n"
                f"可用：{'/'.join(RARITY_LABEL.values())} 或 {'/'.join(RARITIES)}")
    wh = _pet_warehouse(user)
    targets = [p for p in wh if p.get("稀有度") == rarity]
    if not targets:
        return (f"📦 灵宠仓库里没有【{RARITY_LABEL[rarity]}】品质的灵宠\n"
                f"📦 仓库现有 {len(wh)}/{PET_WAREHOUSE_MAX} 只")
    ess = sum(_pet_to_essence(p) for p in targets)
    food_back = sum(_invested_food(p) // 2 for p in targets)
    names = [str(p.get("名称") or "") for p in targets]
    user["灵宠仓库"] = [p for p in wh if p.get("稀有度") != rarity]
    user["灵髓"] = int(user.get("灵髓", 0)) + ess
    user["灵宠粮"] = int(user.get("灵宠粮", 0)) + food_back
    save_data(user_data)
    shown = "、".join(names[:6]) + ("…" if len(names) > 6 else "")
    return (f"🕊️ 已放生 {len(targets)} 只【{RARITY_LABEL[rarity]}】灵宠：{shown}\n"
            f"获得：灵髓 ×{ess}，灵宠粮 ×{food_back}\n"
            f"📦 灵宠仓库剩余 {len(user['灵宠仓库'])}/{PET_WAREHOUSE_MAX} 只")


@zc_command("灵宠池", "灵宠up", "灵宠UP")
async def pet_pool_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    up = weekly_up_pet(group_key)
    if not up:
        return "本周暂无 UP 灵宠"
    rc = RARITY_COLOR.get(up["稀有度"], "")
    elem = ELEMENT_EMOJI.get(up["五行"], "")
    # 展示 UP 灵宠的满级信息
    demo = make_pet(up["名称"], up["稀有度"], up["五行"], random.Random(0))
    demo["等级"] = PET_MAX_LEVEL
    stats = "，".join(f"{k}+{v}" for k, v in pet_stats_of(demo).items()) or "效果型"
    a_effect = demo.get("主动效果", demo["主动"])
    a_mult = demo.get("主动倍率", 1.0)
    sig_note = f"（签名技 ×{a_mult}）" if a_mult > 1.0 else ""
    _dp, _dv = pet_passive_of(demo)
    if user.get("灵宠小保底"):
        small = "已使用"
    else:
        small = f"还剩 {max(1, 10 - int(user.get('灵宠抽卡数', 0)))} 抽必出 A+"
    if user.get("灵宠大保底"):
        big = "本周已出 S+"
    else:
        used = int(user.get("灵宠周抽卡数", 0))
        big = f"本周 {used}/{BIG_PITY_DRAWS}，还剩 {max(1, BIG_PITY_DRAWS - used)} 抽必出 S+"
    lines = [
        f"🐾 本周灵宠池 UP（满级 Lv.{PET_MAX_LEVEL} 预览，实际以抽取为准）",
        f"{rc}【{RARITY_LABEL[up['稀有度']]}】{up['名称']} {elem}{up['五行']}",
        f"属性：{stats}",
        f"被动：{demo['被动']}（{passive_desc(_dp, _dv)}，满级）",
        f"主动：{demo['主动']}{sig_note}（{active_desc(a_effect, PET_MAX_LEVEL)}）",
        "",
        f"🎯 小保底：{small}",
        f"🎯 大保底：{big}",
        "",
        f"💡 同稀有度内抽取权重翻倍",
        f"💡 大保底 55% 概率出本周 UP",
        f"💡 发【购买灵宠令】{PET_TOKEN_COST} 钻/张，常驻原价不限购",
        f"💡 发【抽灵宠】试试手气",
    ]
    img = await _pet_image_seg(demo)
    if not img:
        return [{"type": "text", "data": {"text": "\n".join(lines)}}]
    # 在第二行（UP 名字行）后插图
    name_idx = 1
    head = "\n".join(lines[:name_idx + 1])
    tail = "\n".join(lines[name_idx + 1:])
    return [{"type": "text", "data": {"text": head}},
            img,
            {"type": "text", "data": {"text": tail}}]


# ============ 灵宠等级上限 / 突破提示 ============
def _pet_level_cap(pet):
    """灵宠当前等级上限"""
    idx = min(int(pet.get("突破", 0)), len(PET_LEVEL_CAPS) - 1)
    return PET_LEVEL_CAPS[idx]


def _break_prompt(pet, user):
    """达到上限时提示下次突破所需灵髓"""
    br = int(pet.get("突破", 0))
    if br >= len(PET_BREAK_COST):
        return "已达到最高等级上限 Lv.100"
    cap = PET_LEVEL_CAPS[br]
    need = PET_BREAK_COST[cap]
    have = int(user.get("灵髓", 0))
    return f"已达上限 Lv.{cap}，发【灵宠突破】消耗灵髓 ×{need}（你有 {have}）"


# ============ 抽卡 ============
def _draw_one(user, group_key, rnd=None):
    """单次抽卡，返回 (pet_dict or None, material_text)"""
    r = rnd or random
    up = weekly_up_pet(group_key)
    # 小保底：前 10 抽必出灵宠
    small_pity = (not user.get("灵宠小保底")
                  and int(user.get("灵宠抽卡数", 0)) >= 9)
    # 大保底：100 抽必出 S+
    big_pity = (not user.get("灵宠大保底")
                and int(user.get("灵宠周抽卡数", 0)) >= BIG_PITY_DRAWS - 1)

    is_pet = small_pity or big_pity or r.random() < _fortune_rate(user)[0]
    user["灵宠抽卡数"] = int(user.get("灵宠抽卡数", 0)) + 1
    user["灵宠周抽卡数"] = int(user.get("灵宠周抽卡数", 0)) + 1

    if not is_pet:
        # 物资：低价值材料 / 各种宝箱 / 灵石（抽不到任何武器装备）
        table = [
            (34.0, "灵宠粮", 1, 1),
            (24.0, "灵髓", 1, 1),
            (18.0, "下品灵石", 1, 2),
            (14.0, "宝箱", 1, 1),
            (5.0, "精致宝箱", 1, 1),
            (4.0, "鱼饵", 1, 2),
            (3.0, "种子", 1, 1),
            (2.0, "中品灵石", 1, 1),
            (2.5, "传说宝箱", 1, 1),
            (0.5, "神话宝箱", 1, 1),
        ]
        kind = r.choices([t[1] for t in table], weights=[t[0] for t in table], k=1)[0]
        lo, hi = next((t[2], t[3]) for t in table if t[1] == kind)
        n = r.randint(lo, hi)
        if kind == "鱼饵":
            from plugins.fishing import random_bait
            name = random_bait(r)
            bag = user.get("鱼饵")
            if not isinstance(bag, dict):
                bag = {}
                user["鱼饵"] = bag
            bag[name] = int(bag.get(name, 0) or 0) + n
            return None, (f"鱼饵·{name}", n)
        if kind == "种子":
            from plugins.farm import random_seed, _bag
            name = random_seed(r)
            seeds = _bag(user)["种子"]
            seeds[name] = int(seeds.get(name, 0) or 0) + n
            return None, (f"种子·{name}", n)
        user[kind] = int(user.get(kind, 0)) + n
        label = "普通宝箱" if kind == "宝箱" else kind
        return None, (label, n)

    # 出灵宠
    if big_pity:
        # 大保底：S 80% / SS 15% / SSS 5%，55% 出 UP
        if up and r.random() < BIG_PITY_UP_RATE:
            rarity = up["稀有度"]
            name = up["名称"]
            elem = up["五行"]
        else:
            rarity = r.choices(["S", "SS", "SSS"], weights=[80, 15, 5], k=1)[0]
            name, elem = pick_pet(rarity, r, None)
        user["灵宠大保底"] = True
    elif small_pity:
        # 小保底：偏 C/B/A
        rarity = pick_small_pity_rarity(r)
        name, elem = pick_pet(rarity, r, None)
    else:
        rarity = pick_rarity(r, up)
        name, elem = pick_pet(rarity, r, up)
    # 小保底：只有出 A+（A/S/SS/SSS）才消耗；出 C/B 不消耗，保证前 10 抽内必得 A+
    if rarity in ("A", "S", "SS", "SSS"):
        user["灵宠小保底"] = True
    if rarity in S_PLUS:
        user["灵宠大保底"] = True
    pet = make_pet(name, rarity, elem, r)
    return pet, None


def _pet_warehouse(user):
    """取灵宠仓库列表（懒初始化，防御旧存档）

    携带位/出战位的灵宠不算仓库里的，这里顺手把历史遗留的重复项过滤掉。
    """
    wh = user.get("灵宠仓库")
    if not isinstance(wh, list):
        wh = []
        user["灵宠仓库"] = wh
    carried = user.get("携带灵宠")
    if isinstance(carried, dict):
        # 只去掉「同一个对象」同时留在仓库里的情况。
        # 不能按 (名称,稀有度,等级) 去重：同款灵宠（比如两只 40 级白虎）会被误删。
        kept = [p for p in wh if p is not carried]
        if len(kept) != len(wh):
            user["灵宠仓库"] = kept
            wh = kept
    return wh


def _return_to_warehouse(user, pet):
    """把携带位上的灵宠放回仓库（按对象身份防重复，同款不同只都保留）"""
    if not isinstance(pet, dict):
        return
    wh = _pet_warehouse(user)
    if any(p is pet for p in wh):
        return
    wh.append(pet)


def _promote_from_warehouse(user):
    """出战位空着时，从仓库取第一只补上；返回补上的灵宠或 None"""
    if user.get("灵宠"):
        return None
    wh = _pet_warehouse(user)
    if not wh:
        return None
    pet = wh.pop(0)
    user["灵宠"] = pet
    return pet


def _pet_warehouse_free(user):
    """灵宠仓库剩余空位（满了就别再让新灵宠进来）"""
    return max(0, PET_WAREHOUSE_MAX - len(_pet_warehouse(user)))


def pet_warehouse_full_hint(user, need=1):
    """仓库放不下 need 只时的统一提示；放得下返回空串

    出战位空着时，第一只会直接出战，不占仓库。
    """
    need = max(0, int(need) - (0 if user.get("灵宠") else 1))
    free = _pet_warehouse_free(user)
    if free >= need:
        return ""
    return (f"\n⚠️ 灵宠仓库只剩 {free} 个空位（{len(_pet_warehouse(user))}/{PET_WAREHOUSE_MAX}），"
            f"放不下 {need} 只新灵宠\n"
            "💡 先发【灵宠仓库】放生/出售几只，再来")


def _warehouse_push(user, pet):
    """放入灵宠仓库；仓库已满则自动转灵髓。返回 (是否入库, 转出的灵髓数)"""
    wh = _pet_warehouse(user)
    if len(wh) >= PET_WAREHOUSE_MAX:
        ess = _pet_to_essence(pet)
        user["灵髓"] = int(user.get("灵髓", 0)) + ess
        return False, ess
    wh.append(pet)
    return True, 0


def _grant_pet(user, pet):
    """把抽到的灵宠交给玩家：没有出战灵宠则直接出战，否则放入灵宠仓库"""
    if not user.get("灵宠"):
        user["灵宠"] = pet
        return "new"
    ok, _ = _warehouse_push(user, pet)
    return "stored" if ok else "overflow"


def _pet_card_info(pet, user=None):
    """插件渲染灵宠图鉴卡用的纯展示字段（不联网、不改存档）"""
    if not pet:
        return {}
    lv = int(pet.get("等级", 1))
    stats = pet_stats_of(pet)
    stat_text = "，".join(f"{k}+{v}" for k, v in stats.items()) or "效果型（无属性加成）"
    passive, pval = pet_passive_of(pet)
    active = pet.get("主动", "")
    a_effect = pet.get("主动效果", active)
    if user is not None and not _can_unlock_active(user, pet):
        active_text = f"{active}（{_active_unlock_label(pet)} 解锁）"
    else:
        # 没传 user（图鉴/UP 预览等）时按已解锁展示效果，避免误标「未解锁」
        active_text = f"{active}（{active_desc(a_effect, lv)}）"
    return {
        "名称": pet.get("名称", ""),
        "稀有度": pet.get("稀有度", ""),
        "稀有度名": RARITY_LABEL.get(pet.get("稀有度", ""), ""),
        "五行": pet.get("五行", ""),
        "等级": lv,
        "亲密": pet_bond(pet),
        "attrs": [
            ["五行", f"{ELEMENT_EMOJI.get(pet.get('五行', ''), '')}{pet.get('五行', '')}"],
            ["等级", f"Lv.{lv}"],
        ],
        "段落": [
            f"属性：{stat_text}",
            f"被动：{passive}（{passive_desc(passive, pval)}）",
            f"主动：{active_text}",
        ],
        "页脚": "灵宠图鉴",
    }


async def _pet_pair_seg(user, title="我的灵宠"):
    """出战位 + 携带位双卡图：各一张立绘 + 属性 + 亲密条"""
    from plugins.apis import get_pet_image_cached
    from plugins.pet_data import pet_passive_of

    slots = []
    for tag, key in (("出战", "灵宠"), ("携带", "携带灵宠")):
        pet = user.get(key)
        if not isinstance(pet, dict):
            slots.append({"tag": tag, "名称": "（空）", "稀有度": "", "稀有度名": "",
                          "五行": "", "等级": 0, "亲密": 0, "属性": "", "被动": "",
                          "file": ""})
            continue
        info = _pet_card_info(pet, user)
        paras = info.get("段落") or []
        path = get_pet_image_cached(pet)
        if not path:
            # 没缓存才现抓，且最多等 6 秒——不能让面板卡住
            try:
                path = await asyncio.wait_for(
                    asyncio.to_thread(get_pet_image, pet), timeout=6)
            except Exception:  # noqa: BLE001 超时/抓不到都用占位
                path = None
        slots.append({
            "tag": tag,
            "名称": info.get("名称", ""),
            "稀有度": info.get("稀有度", ""),
            "稀有度名": info.get("稀有度名", ""),
            "五行": info.get("五行", ""),
            "等级": info.get("等级", 1),
            "亲密": pet_bond(pet),
            "属性": "，".join(f"{k}+{v}" for k, v in pet_stats_of(pet).items()) or "效果型",
            "被动": paras[1] if len(paras) > 1 else "",
            "主动": paras[2] if len(paras) > 2 else "",
            "file": "file:///" + str(path).replace("\\", "/") if path else "",
        })
    return {"type": "image", "data": {"pet_pair": {
        "标题": title,
        "槽位": slots,
        "页脚": f"出战会追击 · 携带给全域加成 +{pet_carry_bonus(user) * 100:.1f}%",
    }}}


async def _pet_pair_segs(user_key, user):
    """查看 灵宠：一句话状态 + 双卡图"""
    lines = [qq_t("我的灵宠"), ""]
    for tag, key, how in (("出战", "灵宠", "灵宠出战 序号"),
                          ("携带", "携带灵宠", "携带 序号")):
        pet = user.get(key)
        if isinstance(pet, dict):
            lines.append(f"{tag}：{pet.get('名称')} Lv.{pet.get('等级', 1)}"
                         f" · 亲密 {pet_bond(pet)}/100")
        else:
            lines.append(f"{tag}：空着（发【{how}】选一只）")
    lines += ["", f"📈 携带加成：+{pet_carry_bonus(user) * 100:.1f}%（副本/钓鱼/种地）",
              f"📦 仓库：{len(_pet_warehouse(user))} 只 · 灵宠粮 {int(user.get('灵宠粮', 0))}",
              "💡 灵宠 / 灵宠仓库 / 携带 序号 / 取消携带", qq_f()]
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}},
            await _pet_pair_seg(user)]


async def _pet_image_seg(pet):
    """异步获取灵宠图鉴消息段；抓不到立绘也照发，卡片上画「(无)」占位"""
    try:
        path = await asyncio.to_thread(get_pet_image, pet)
    except Exception:
        path = None
    return {"type": "image", "data": {
        "file": "file:///" + str(path).replace("\\", "/") if path else "",
        "pet": _pet_card_info(pet),
    }}


async def _pet_gallery_seg(pets, title=""):
    """多只灵宠拼一张长图

    已缓存的图直接读；没有缓存的并发现抓（最多 6 个并发），抓不到的画「(无)」。
    返回 image 段（data 里带 pets 列表）或 None。
    """
    from plugins.apis import get_pet_image, get_pet_image_cached
    targets = [p for p in pets if p]
    if not targets:
        return None
    sem = asyncio.Semaphore(6)

    async def one(pet):
        path = get_pet_image_cached(pet)
        if path:
            return pet, path
        async with sem:
            try:
                path = await asyncio.to_thread(get_pet_image, pet)
            except Exception:
                path = None
        return pet, path

    results = await asyncio.gather(*(one(p) for p in targets))
    # 抓不到立绘也保留条目，拼图里那一格显示「(无)」
    items = [
        {
            **_pet_card_info(pet),
            "file": "file:///" + str(path).replace("\\", "/") if path else "",
        }
        for pet, path in results
    ]
    return {"type": "image", "data": {"pets": items, "标题": title}}


@zc_command("抽灵宠", "灵宠单抽")
async def pet_draw(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    lock = _pet_lock_check(ctx, user)
    if lock:
        return lock

    hint = pet_warehouse_full_hint(user, 1)
    if hint:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": hint}}]

    tokens = int(user.get("灵宠令", 0))
    if tokens < SINGLE_DRAW_TOKEN:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n灵宠令不足：需要 {SINGLE_DRAW_TOKEN} 张，你有 {tokens} 张\n"
                    f"💡 发【购买灵宠令】花钻石购买（5钻/张，常驻原价不限购）")}}]

    user["灵宠令"] = tokens - SINGLE_DRAW_TOKEN
    bot.bump_newbie_task(user, "抽灵宠")
    pet, mat = _draw_one(user, group_key)
    save_data(user_data)

    if mat:
        mat_label, mat_n = mat
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🎴 单抽结果：{mat_label}×{mat_n}\n"
                    f"剩余灵宠令：{user['灵宠令']} 张"
                    f"{_luck_line(user)}{_pity_line(user)}{_next_draw_line()}")}}]

    rc = RARITY_COLOR.get(pet["稀有度"], "")
    elem = ELEMENT_EMOJI.get(pet["五行"], "")
    stats = "，".join(f"{k}+{v}" for k, v in pet["属性"].items()) or "效果型"
    result = _grant_pet(user, pet)
    save_data(user_data)

    if result == "new":
        segs = [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🎉 恭喜获得灵宠！\n"
                    f"{_pull_quip(pet['稀有度'])}{_poem_line()}\n\n"
                    f"{rc}【{RARITY_LABEL[pet['稀有度']]}】{pet['名称']} "
                    f"{elem}{pet['五行']}")}}]
        img = await _pet_image_seg(pet)
        if img:
            segs.append(img)
        segs.append({"type": "text", "data": {"text": (
                    f"\n属性：{stats}\n"
                    f"被动：{_passive_line(pet)}\n"
                    f"主动：{pet['主动']}（{_active_unlock_label(pet)} 解锁）\n"
                    f"发【灵宠】查看详情"
                    f"{_luck_line(user)}{_pity_line(user)}{_next_draw_line()}")}})
        return segs
    else:
        overflow = result == "overflow"
        head_txt = (f"\n🎉 抽到灵宠！仓库已满（{PET_WAREHOUSE_MAX}只），已自动转灵髓"
                    if overflow else
                    "\n🎉 抽到灵宠！已放入灵宠仓库")
        segs = [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"{head_txt}\n"
                    f"{_pull_quip(pet['稀有度'])}{_poem_line()}\n\n"
                    f"{rc}【{RARITY_LABEL[pet['稀有度']]}】{pet['名称']} "
                    f"{elem}{pet['五行']}｜{stats}")}}]
        img = await _pet_image_seg(pet)
        if img:
            segs.append(img)
        wh_n = len(_pet_warehouse(user))
        tip = ("💡 灵宠放生 序号/品质：清仓库｜灵宠出售 序号：挂市场"
               if overflow else
               "💡 灵宠仓库：查看｜灵宠出战 序号：切换出战\n"
               "💡 灵宠放生 序号/品质：清仓库｜灵宠出售 序号：挂市场")
        segs.append({"type": "text", "data": {"text": (
                    f"\n被动：{pet['被动']}｜主动：{pet['主动']}\n\n"
                    f"📦 灵宠仓库现有 {wh_n}/{PET_WAREHOUSE_MAX} 只\n"
                    f"{tip}"
                    f"{_luck_line(user)}{_pity_line(user)}{_next_draw_line()}")}})
        return segs


@zc_command("灵宠十连", "十连灵宠")
async def pet_draw_ten(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    lock = _pet_lock_check(ctx, user)
    if lock:
        return lock

    # 十连最多一次出 10 只：只要求至少留 3 格，真出多了就自动转灵髓
    hint = pet_warehouse_full_hint(user, 3)
    if hint:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    hint + "\n💡 十连最多出 10 只，放不下的会自动转灵髓，"
                    "所以至少要留 3 格")}}]

    tokens = int(user.get("灵宠令", 0))
    if tokens < TEN_DRAW_TOKEN:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n灵宠令不足：十连需要 {TEN_DRAW_TOKEN} 张，你有 {tokens} 张\n"
                    f"💡 发【购买灵宠令】花钻石购买")}}]

    user["灵宠令"] = tokens - TEN_DRAW_TOKEN
    bot.bump_newbie_task(user, "抽灵宠")
    pets = []
    mats = {}
    for _ in range(10):
        pet, mat = _draw_one(user, group_key)
        if pet:
            pets.append(pet)
        else:
            label, n = mat
            mats[label] = mats.get(label, 0) + n
    save_data(user_data)

    lines = ["🎴 十连结果："]
    if mats:
        lines.append("📦 物资：" + "，".join(f"{k}×{v}" for k, v in mats.items()))
    if pets:
        lines.append(f"\n✨ 获得 {len(pets)} 只灵宠（全部入库，不自动分解）：")
        for i, p in enumerate(pets):
            rc = RARITY_COLOR.get(p["稀有度"], "")
            rl = RARITY_LABEL.get(p["稀有度"], "")
            elem = ELEMENT_EMOJI.get(p["五行"], "")
            result = _grant_pet(user, p)
            if result == "new":
                mark = "　← 直接出战"
            elif result == "overflow":
                mark = "　→ 仓库已满，转灵髓"
            else:
                mark = "　→ 入仓库"
            lines.append(f"  {rc}【{rl}·{p['稀有度']}】{elem}{p['五行']} "
                         f"{p['名称']} Lv.{p.get('等级', 1)}{mark}")
        best = max(pets, key=lambda x: RARITIES.index(x["稀有度"]))
        lines.append(f"\n{_pull_quip(best['稀有度'])}{_poem_line()}")
        lines.append(f"📦 灵宠仓库现有 {len(_pet_warehouse(user))}/{PET_WAREHOUSE_MAX} 只")
        lines.append("💡 灵宠仓库：查看｜灵宠出战 序号：切换出战")
        lines.append("💡 灵宠放生 序号/品质：清理仓库｜灵宠出售 序号：挂市场")
        save_data(user_data)
    else:
        lines.append("（本次未出灵宠）")
    lines.append(f"\n剩余灵宠令：{user['灵宠令']} 张")
    lines.append(f"{_luck_line(user)}{_pity_line(user)}{_next_draw_line()}")
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]
    # 十连一次出一堆灵宠，全部拼成一张长图，避免刷屏
    gallery = await _pet_gallery_seg(
        pets, f"本次获得 {len(pets)} 只灵宠" if pets else ""
    )
    if gallery:
        segs.append(gallery)
    return segs


# ============ 灵宠 → 灵髓 转化 ============
def _pet_to_essence(pet):
    """灵宠转灵髓：按稀有度打底，再补上等级与突破投入的一部分"""
    table = {"C": 5, "B": 12, "A": 25, "S": 50, "SS": 90, "SSS": 160}
    base = table.get(pet.get("稀有度"), 1)
    grown = max(0, int(pet.get("等级", 1)) - 1) * 2
    broken = max(0, int(pet.get("突破", 0) or 0)) * 15
    return base + grown + broken


@zc_command("灵宠出售")
async def pet_sell(ctx):
    """灵宠出售：引导玩家用【灵宠出售 序号】卖仓库里的，或【出售现有灵宠】卖出战那只"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    if user.get("灵宠待售"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 先处理待定价的灵宠：【灵宠定价 价格】或【取消灵宠出售】")}}]
    owned = user.get("灵宠")
    wh_n = len(_pet_warehouse(user))
    tip = ("发【灵宠仓库】查看仓库，用【灵宠出售 序号】挂市场；"
           "【出售现有灵宠】可卖当前出战那只") if owned else "你还没有灵宠"
    if wh_n:
        tip = f"仓库里有 {wh_n} 只，发【灵宠出售 序号】挂市场"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n{tip}"}}]


@zz_command(r"^灵宠出售\s*(\d+)$")
async def pet_sell_warehouse(ctx):
    """把灵宠仓库里指定序号的灵宠取出，等待定价上架"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    if user.get("灵宠待售"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 先处理待定价的灵宠：【灵宠定价 价格】或【取消灵宠出售】")}}]
    wh = _pet_warehouse(user)
    if not wh:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n📦 灵宠仓库是空的"}}]
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(wh):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n序号超出范围（当前仓库共 {len(wh)} 只）"}}]
    pet = wh.pop(idx - 1)
    user["灵宠待售"] = pet
    save_data(user_data)
    rc = RARITY_COLOR.get(pet["稀有度"], "")
    head = (f"\n💰 准备出售：{rc}【{RARITY_LABEL[pet['稀有度']]}】{pet['名称']}")
    tail = ("\n请输入价格：【灵宠定价 铜币数】\n"
            "（例如 灵宠定价 5000，挂到市场后其他玩家可购买）")
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": head}}]
    img = await _pet_image_seg(pet)
    if img:
        segs.append(img)
    segs.append({"type": "text", "data": {"text": tail}})
    return segs


@zz_command(r"^灵宠定价\s*(\d+)$")
async def pet_price(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    pet = user.get("灵宠待售")
    if not pet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n没有待定价的灵宠，先【灵宠出售】"}}]
    price = int(ctx.match.group(1))
    if price < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n价格需大于 0 铜币"}}]
    # 贷款期间禁止用市场（和装备上架保持一致，防止转移资产）
    from plugins.bank import loan_active
    if loan_active(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能用市场\n先发【还债】结清贷款")}}]
    # 挂到市场
    from plugins.shop import market_load, market_save, MARKET_FEE
    market = market_load()
    used = {int(m.get("id", 0)) for m in market if str(m.get("群")) == str(group_key)}
    new_id = 1
    while new_id in used:
        new_id += 1
    entry = {
        "群": str(group_key), "卖家": str(user_key), "卖家昵称": ctx.nickname,
        "名称": pet["名称"], "类型": "灵宠", "品质": pet["稀有度"],
        "强化": 0, "价格": price, "时间": _t.time(),
        "灵宠数据": pet, "id": new_id,
    }
    market.append(entry)
    market_save(market)
    user["灵宠待售"] = None
    save_data(user_data)
    rc = RARITY_COLOR.get(pet["稀有度"], "")
    head = (f"\n✅ 灵宠已上架（编号 {new_id}）：\n"
            f"{rc}【{RARITY_LABEL[pet['稀有度']]}】{pet['名称']} "
            f"{ELEMENT_EMOJI.get(pet['五行'], '')}{pet['五行']}")
    tail = (f"\n价格：{price} 铜币\n"
            f"💡 发【市场 灵宠】查看，成交扣 5% 交易税")
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": head}}]
    img = await _pet_image_seg(pet)
    if img:
        segs.append(img)
    segs.append({"type": "text", "data": {"text": tail}})
    return segs


@zc_command("出售现有灵宠", "灵宠出售当前")
async def pet_sell_owned(ctx):
    """把当前正在使用的灵宠挂到市场出售"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    if user.get("灵宠待售"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 已有一只灵宠在待定价，发【灵宠定价 价格】或【取消灵宠出售】")}}]
    pet = user.get("灵宠")
    if not pet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你还没有灵宠"}}]
    user["灵宠待售"] = pet
    user["灵宠"] = None
    if user.get("携带灵宠") is pet:
        user["携带灵宠"] = None
        user["携带来源"] = ""
    promoted = _promote_from_warehouse(user)
    save_data(user_data)
    rc = RARITY_COLOR.get(pet["稀有度"], "")
    head = (f"\n💰 已取出当前灵宠：{rc}【{RARITY_LABEL[pet['稀有度']]}】"
            f"{pet['名称']}")
    tip2 = (f"\n📦 已自动从仓库补上出战：{promoted['名称']}" if promoted else "")
    tail = (f"{tip2}\n发【灵宠定价 铜币数】挂到市场\n"
            f"💡 不想卖了可发【取消灵宠出售】收回")
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": head}},
            {"type": "text", "data": {"text": tail}}]
    return segs


@zc_command("取消灵宠出售", "取消出售灵宠")
async def pet_cancel_sell(ctx):
    """撤回待定价的灵宠"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    pet = user.get("灵宠待售")
    if not pet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n没有待出售的灵宠"}}]
    user["灵宠待售"] = None
    if not user.get("灵宠"):
        user["灵宠"] = pet
        back_tip = "已重新出战"
    else:
        _pet_warehouse(user).append(pet)
        back_tip = f"已放回灵宠仓库（{len(_pet_warehouse(user))} 只）"
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n↩️ 已撤回【{pet['名称']}】，未上架市场，{back_tip}")}}]


# ============ 灵宠放生 ============
RELEASE_CONFIRM_SECONDS = 300


def _invested_food(pet):
    """该灵宠累计吃掉的灵宠粮份数（按已获得经验折算）"""
    lv = int(pet.get("等级", 1))
    exp = sum(exp_needed(i) for i in range(1, lv)) + int(pet.get("经验", 0) or 0)
    return int(exp // PET_FOOD_EXP)


@zc_command("灵宠放生", "放生灵宠")
async def pet_release(ctx):
    """清空当前灵宠，返还灵髓 + 一半已投入灵宠粮（需二次确认）"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    if user.get("灵宠待售"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 先处理待定价的灵宠：【灵宠定价 价格】或【取消灵宠出售】")}}]
    pet = user.get("灵宠")
    if not pet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你还没有灵宠"}}]
    essence = _pet_to_essence(pet)
    food_back = _invested_food(pet) // 2
    user["灵宠放生待确认"] = {
        "名称": pet["名称"], "稀有度": pet["稀有度"],
        "等级": int(pet.get("等级", 1)), "时间": _t.time(),
    }
    save_data(user_data)
    rc = RARITY_COLOR.get(pet["稀有度"], "")
    elem = ELEMENT_EMOJI.get(pet["五行"], "")
    head = (f"\n⚠️ 确认放生这只灵宠？\n"
            f"{rc}【{RARITY_LABEL[pet['稀有度']]}】{pet['名称']} "
            f"{elem}{pet['五行']}｜Lv.{pet['等级']}")
    tail = (f"\n\n放生后灵宠消失，返还：\n"
            f"💠 灵髓 ×{essence}（按稀有度）\n"
            f"🍖 灵宠粮 ×{food_back}（已投入的一半）\n\n"
            f"确认请发【确认放生】（5 分钟内有效）")
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": head}}]
    img = await _pet_image_seg(pet)
    if img:
        segs.append(img)
    segs.append({"type": "text", "data": {"text": tail}})
    return segs


@zc_command("确认放生", "确认灵宠放生")
async def pet_release_confirm(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    pet = user.get("灵宠")
    pending = user.get("灵宠放生待确认")
    if not pet or not isinstance(pending, dict):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n没有待确认的放生，先发【灵宠放生】"}}]
    if (_t.time() - float(pending.get("时间", 0)) > RELEASE_CONFIRM_SECONDS
            or pending.get("名称") != pet["名称"]
            or pending.get("稀有度") != pet["稀有度"]
            or int(pending.get("等级", 0)) != int(pet.get("等级", 1))):
        user["灵宠放生待确认"] = None
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⏰ 确认已失效（超时或灵宠有变化），请重新发【灵宠放生】")}}]
    essence = _pet_to_essence(pet)
    food_back = _invested_food(pet) // 2
    user["灵髓"] = int(user.get("灵髓", 0)) + essence
    user["灵宠粮"] = int(user.get("灵宠粮", 0)) + food_back
    user["灵宠"] = None
    if user.get("携带灵宠") is pet:
        user["携带灵宠"] = None
        user["携带来源"] = ""
    promoted = _promote_from_warehouse(user)
    user["灵宠放生待确认"] = None
    save_data(user_data)
    auto = f"\n📦 已自动从仓库补上出战：{promoted['名称']}" if promoted else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🕊️ 已放生【{pet['名称']}】\n"
                f"获得：灵髓 ×{essence}，灵宠粮 ×{food_back}{auto}\n"
                f"💡 发【抽灵宠】重新抽一只吧")}}]


# ============ 灵宠升级 ============
def _do_level_up(user, pet=None):
    """反复升级直到经验不够或达到当前上限；返回升级次数"""
    pet = pet or user.get("灵宠")
    if not pet:
        return 0
    cap = min(PET_MAX_LEVEL, _pet_level_cap(pet))
    up = 0
    while pet["等级"] < cap:
        need = exp_needed(pet["等级"])
        if pet["经验"] < need:
            break
        pet["经验"] -= need
        pet["等级"] += 1
        up += 1
    return up


def _levelup_target(user, arg):
    """选升级目标：空/出战=出战位，携带=携带位，数字=仓库第 N 只

    返回 (pet, 位置说明)；找不到时返回 (None, 错误提示)
    """
    if arg == "携带":
        pet = user.get("携带灵宠")
        if not isinstance(pet, dict):
            return None, "携带位没有灵宠\n💡 发【携带 序号】先带上一只"
        if user.get("携带来源") == "出战" and isinstance(user.get("灵宠"), dict):
            # 旧存档里携带位是出战灵宠的副本，喂它等于喂影子，统一转到出战本体
            return user["灵宠"], "出战位（与携带同一只）"
        return pet, "携带位"
    if arg and str(arg).isdigit():
        idx = int(arg)
        wh = _pet_warehouse(user)
        if idx < 1 or idx > len(wh):
            return None, f"仓库里没有第 {idx} 只灵宠（共 {len(wh)} 只）"
        return wh[idx - 1], f"仓库第 {idx} 只"
    pet = user.get("灵宠")
    if not pet:
        return None, "你还没有灵宠"
    return pet, "出战位"


@zz_command(r"^(?:灵宠升级|升级灵宠)(?:\s*(出战|携带|\d+))?$")
async def pet_levelup(ctx):
    """普通升级：消耗所有灵宠粮换经验（可指定出战/携带/仓库序号）"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    lock = _pet_lock_check(ctx, user)
    if lock:
        return lock
    pet, where = _levelup_target(user, ctx.match.group(1) if ctx.match else None)
    if not pet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + where}}]
    food = int(user.get("灵宠粮", 0))
    if food <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n灵宠粮不足，无法升级\n"
                    "💡 发【抽灵宠】获取，或用【灵宠升级 下品灵石】")}}]
    cap = min(PET_MAX_LEVEL, _pet_level_cap(pet))
    if pet["等级"] >= cap:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + _break_prompt(pet, user)}}]
    exp = food * PET_FOOD_EXP
    user["灵宠粮"] = 0
    pet["经验"] = int(pet.get("经验", 0)) + exp
    ups = _do_level_up(user, pet)
    save_data(user_data)
    tip = ""
    if pet["等级"] >= cap:
        tip = "\n" + _break_prompt(pet, user)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🍖 消耗灵宠粮 ×{food}（{where}：{pet.get('名称')}）\n"
                f"获得 {exp} 经验，升级 {ups} 次\n"
                f"当前：Lv.{pet['等级']}（{pet['经验']}/{exp_needed(pet['等级'])}）"
                f"｜上限 Lv.{cap}{tip}")}}]


PET_BOND_MAX = 100          # 亲密度上限
PET_BOND_ACT_CHANCE = 0.60  # 灵宠真正出力时，60% 概率 +1 亲密
PET_BOND_LAZY = 20          # 亲密低于这个数，副本里会偷懒不出战
PET_BOND_HIT_BASE = 0.15    # 出战追击基础系数
PET_BOND_HIT_GAIN = 0.15    # 亲密满时额外系数（0.15~0.30）


def pet_bond_roll(user, slot="出战", chance=None):
    """灵宠实际发挥作用后调用：60% 概率亲密 +1，返回是否增加

    slot：出战 = user['灵宠']；携带 = user['携带灵宠']
    调用方负责 save_data（一般放在动作结算的保存前）
    """
    if random.random() >= (PET_BOND_ACT_CHANCE if chance is None else chance):
        return 0
    pet = user.get("灵宠") if slot == "出战" else user.get("携带灵宠")
    if not isinstance(pet, dict):
        return 0
    bond = pet_bond(pet)
    if bond >= PET_BOND_MAX:
        return 0
    pet["亲密"] = bond + 1
    return 1


def pet_bond(pet):
    """灵宠亲密度（0~100），老存档没有该字段按 0 处理"""
    return max(0, min(PET_BOND_MAX, int((pet or {}).get("亲密", 0) or 0)))


def pet_carry_bonus(user):
    """携带位灵宠给其他系统的加成系数：稀有度 1.5%~9%，亲密再加最多 3%"""
    pet = user.get("携带灵宠")
    if not isinstance(pet, dict):
        return 0.0
    rarity = pet.get("稀有度", "C")
    idx = RARITIES.index(rarity) if rarity in RARITIES else 0
    return (idx + 1) * 0.015 + pet_bond(pet) / PET_BOND_MAX * 0.03


def pet_hit_mult(pet):
    """出战位灵宠的追击系数：亲密越高打得越狠"""
    return PET_BOND_HIT_BASE + pet_bond(pet) / PET_BOND_MAX * PET_BOND_HIT_GAIN


@zz_command(r"^携带\s*(\d+)?$")
async def pet_carry(ctx):
    """把一只灵宠设为携带位（不带序号=当前出战的那只）"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    raw = ctx.match.group(1) if ctx.match else None
    prev = user.get("携带灵宠")
    prev_src = user.get("携带来源") if isinstance(prev, dict) else ""
    if raw:
        idx = int(raw)
        bag = _pet_warehouse(user)
        if idx < 1 or idx > len(bag):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n仓库里没有第 {idx} 只灵宠（共 {len(bag)} 只）"}}]
        pet = bag.pop(idx - 1)
        source = "仓库"
    else:
        pet = user.get("灵宠")
        if not pet:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n你还没有灵宠\n💡 发【抽灵宠】"}}]
        # 直接引用出战灵宠本体：携带位升级/亲密都落在同一只身上，不会被复制成两只
        source = "出战"
    # 先切到新目标，再把上一只放回仓库：
    # _pet_warehouse 会按「当前携带灵宠」过滤，顺序反了会把旧携带从仓库里抹掉
    user["携带灵宠"] = pet
    user["携带来源"] = source
    if prev_src == "仓库" and isinstance(prev, dict) and prev is not pet:
        _return_to_warehouse(user, prev)
    save_data(user_data)
    bonus = pet_carry_bonus(user)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🐾 已携带【{pet.get('名称')}】（{RARITY_LABEL.get(pet.get('稀有度', ''), '')}）\n"
                f"💗 亲密 {pet_bond(pet)}/{PET_BOND_MAX}\n"
                f"📈 其他系统加成 +{bonus * 100:.1f}%（副本/钓鱼/种地）\n"
                "💡 取消携带｜携带 序号（从仓库里选）")}}]


@zc_command("取消携带")
async def pet_uncarry(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    if not user.get("携带灵宠"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你现在没有携带灵宠"}}]
    pet = user.get("携带灵宠")
    src = user.get("携带来源") or ""
    # 先清空携带位，再决定归还：顺序反了 _pet_warehouse 会把这只当成「正在携带」过滤掉
    user["携带灵宠"] = None
    user["携带来源"] = ""
    back = src == "仓库" and isinstance(pet, dict)
    if back:
        _return_to_warehouse(user, pet)
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n🐾 已取消携带" + (
                "（已放回仓库）" if back else "")}}]


def _exp_to_cap(pet, cap):
    """升到当前上限还需要的经验（避免喂过头把经验沉没）"""
    need = 0
    lv = int(pet.get("等级", 1))
    cur = int(pet.get("经验", 0))
    while lv < int(cap):
        need += max(0, exp_needed(lv) - cur)
        cur = 0
        lv += 1
    return need


@zz_command(r"^灵宠升级\s*(出战|携带|\d+)?\s*(下品灵石|中品灵石|上品灵石)(?:\s*(\d+))?$")
async def pet_levelup_stone(ctx):
    """灵石升级：下品/中品/上品，可指定数量与目标（默认出战位）"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    lock = _pet_lock_check(ctx, user)
    if lock:
        return lock
    pet, where = _levelup_target(user, ctx.match.group(1))
    if not pet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + where}}]
    cap = min(PET_MAX_LEVEL, _pet_level_cap(pet))
    if pet["等级"] >= cap:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + _break_prompt(pet, user)}}]
    stone = ctx.match.group(2)
    raw = ctx.match.group(3)
    have = int(user.get(stone, 0))
    if raw:
        n = int(raw)
        if n <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n数量需大于 0"}}]
        if have < n:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n{stone}不足：需要 {n}，你有 {have}")}}]
    else:
        n = have
    if n <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你没有{stone}"}}]
    # 只吃到上限为准，多喂的经验会沉没，直接按需要的数量收
    per = STONE_EXP[stone]
    need_exp = _exp_to_cap(pet, cap)
    n = min(n, max(1, (need_exp + per - 1) // per))
    if need_exp <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + _break_prompt(pet, user)}}]
    exp = n * per
    user[stone] = have - n
    pet["经验"] = int(pet.get("经验", 0)) + exp
    ups = _do_level_up(user, pet)
    save_data(user_data)
    tip = ""
    if pet["等级"] >= cap:
        tip = "\n" + _break_prompt(pet, user)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🪨 消耗 {stone} ×{n}（{where}：{pet.get('名称')}）\n"
                f"获得 {exp} 经验（{STONE_EXP[stone]}/个），升级 {ups} 次\n"
                f"当前：Lv.{pet['等级']}（{pet['经验']}/{exp_needed(pet['等级'])}）"
                f"｜上限 Lv.{cap}{tip}")}}]


# ============ 灵宠突破 ============
@zc_command("灵宠突破", "突破灵宠")
async def pet_breakthrough(ctx):
    """消耗灵髓提升等级上限"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    lock = _pet_lock_check(ctx, user)
    if lock:
        return lock
    pet = user.get("灵宠")
    if not pet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你还没有灵宠"}}]
    br = int(pet.get("突破", 0))
    if br >= len(PET_BREAK_COST):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n已达到最高等级上限 Lv.100"}}]
    cap = PET_LEVEL_CAPS[br]
    need = PET_BREAK_COST[cap]
    if pet["等级"] < cap:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n需先把灵宠升到 Lv.{cap}（当前 Lv.{pet['等级']}）才能突破")}}]
    have = int(user.get("灵髓", 0))
    if have < need:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n突破需要灵髓 ×{need}，你有 {have}\n"
                    f"💡 重复灵宠转化可获得灵髓")}}]
    user["灵髓"] = have - need
    pet["突破"] = br + 1
    save_data(user_data)
    new_cap = PET_LEVEL_CAPS[br + 1]
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n💠 突破成功！\n"
                f"消耗灵髓 ×{need}，等级上限提升至 Lv.{new_cap}\n"
                f"当前：Lv.{pet['等级']}｜剩余灵髓 {user['灵髓']}")}}]


# ============ 购买灵宠令 ============
@zz_command(r"^购买\s*(\d*)\s*灵宠令\s*(\d+)?$")
async def buy_pet_token(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_pet_fields(user)
    g1 = ctx.match.group(1) or ""
    g2 = ctx.match.group(2) or ""
    n = int(g1 or g2 or 1)
    if n < 1:
        n = 1
    cost = n * PET_TOKEN_COST
    if int(user.get("钻石", 0)) < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n钻石不足：需要 {cost}，你有 {user.get('钻石', 0)}")}}]
    user["钻石"] = int(user["钻石"]) - cost
    user["灵宠令"] = int(user.get("灵宠令", 0)) + n
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🎴 购买成功：灵宠令 ×{n}，花费 💎{cost}\n"
                f"当前灵宠令：{user['灵宠令']} 张（常驻原价 {PET_TOKEN_COST} 钻/张，不限购）")}}]


# ============ PVE 战斗加成（不写入 equip_stats，避免污染 PVP） ============
def _can_unlock_active(user, pet):
    """判断玩家境界是否够解锁灵宠主动技

    解锁条件：玩家境界 >= ACTIVE_UNLOCK_REALM[pet稀有度]
    主动技威力仍由灵宠等级决定（刚解锁就是该等级威力）。
    """
    if not isinstance(pet, dict):
        return False
    rarity = pet.get("稀有度", "")
    need = ACTIVE_UNLOCK_REALM.get(rarity, ACTIVE_UNLOCK_REALM_DEFAULT)
    user_realm = int((user or {}).get("境界", 0) or 0)
    return user_realm >= need


def _active_unlock_label(pet):
    """展示用：主动技需要的境界名（给图鉴/面板显示）"""
    rarity = pet.get("稀有度", "") if isinstance(pet, dict) else ""
    need = ACTIVE_UNLOCK_REALM.get(rarity, ACTIVE_UNLOCK_REALM_DEFAULT)
    from plugins.cultivation_data import realm_name
    return realm_name(need)


def pet_pve_bonus(user):
    """返回灵宠在 PVE 中的属性加成与效果；PVP 不调用此函数。

    返回 dict：
      stats: {攻击,防御,生命,暴击,暴伤} 加成
      passive: (被动名, 数值) 或 None
      active: (效果类型, 等级, 倍率, 显示名) 或 None（10级以下为 None）
      element_match: bool（灵宠五行 == 玩家五行，触发 +5%）
    """
    pet = user.get("灵宠")
    if not isinstance(pet, dict):
        return {"stats": {}, "passive": None, "active": None,
                "element_match": False}
    stats = pet_stats_of(pet)
    pname = pet.get("被动")
    # "随机"被动：每场随机选一种（强度按 pval）
    if pname == "随机":
        from plugins.pet_data import ELEMENT_PASSIVES
        import random as _r
        all_passives = []
        for v in ELEMENT_PASSIVES.values():
            all_passives.extend(v)
        all_passives = [p for p in all_passives if p != "随机"]
        pname = _r.choice(all_passives)
    lv = int(pet.get("等级", 1))
    pval = passive_value(pname, pet.get("被动值", 0),
                         pet.get("稀有度", "C"), lv) if pname else 0.0
    passive = (pname, pval) if pname else None
    if _can_unlock_active(user, pet):
        a_disp = pet.get("主动", "")
        a_effect = pet.get("主动效果") or ""
        if a_effect not in ("烈焰弹", "回春", "岩甲", "金刃", "水幕", "混沌"):
            # 老存档 / 缺字段：按签名技能或名字反查一次，避免技能取值 KeyError 直接失效
            from plugins.pet_data import SIGNATURE_ACTIVE
            sig = SIGNATURE_ACTIVE.get(pet.get("名称") or "")
            a_effect = sig[1] if sig else "烈焰弹"
        a_mult = float(pet.get("主动倍率", 1.0))
        active = (a_effect, lv, a_mult, a_disp)
    else:
        active = None
    player_elem = user.get("五行属性", "") or ""
    pet_elem = pet.get("五行", "")
    match = bool(player_elem and pet_elem and player_elem != "普通"
                 and player_elem == pet_elem)
    return {"stats": stats, "passive": passive, "active": active,
            "element_match": match}


# ============ 查看 某灵宠 ============
def find_user_pet(user, name):
    """在自己的出战灵宠 / 灵宠仓库里按名称找一只"""
    pet = user.get("灵宠")
    if isinstance(pet, dict) and pet.get("名称") == name:
        return pet
    for p in user.get("灵宠仓库") or []:
        if isinstance(p, dict) and p.get("名称") == name:
            return p
    return None


def find_pool_pet(name):
    """在灵宠池里按名字找 (稀有度, 五行)，找不到返回 None"""
    for rarity, lst in PET_POOL.items():
        for pname, elem in lst:
            if pname == name:
                return rarity, elem
    return None


async def pet_info_segs(user_key, user, name):
    """查看 <灵宠>：优先看自己拥有的，没有就给图鉴信息；不是灵宠返回 None"""
    if name in ("灵宠", "我的灵宠", "宠物", "查看灵宠"):
        return await _pet_pair_segs(user_key, user)
    pet = find_user_pet(user, name)
    if pet:
        return await pet_detail_segs(user_key, pet)
    info = find_pool_pet(name)
    if not info:
        return None
    from plugins.apis import get_pet_image, get_pet_image_cached
    rarity, elem = info
    from plugins.pet_data import ELEMENT_PASSIVES, ELEMENT_ACTIVE
    rc = RARITY_COLOR.get(rarity, "")
    rl = RARITY_LABEL.get(rarity, rarity)
    em = ELEMENT_EMOJI.get(elem, "")
    lines = [qq_t("灵宠图鉴"), "",
             "（图鉴信息，你还没有这只灵宠）",
             f"{rc}{rl}｜{em}{elem}｜{name}",
             f"🌀 被动：{' / '.join(ELEMENT_PASSIVES.get(elem, []))}（抽取时固定其一）",
             f"⚔️ 主动：{ELEMENT_ACTIVE.get(elem, '')}",
             f"🔒 等级上限：{PET_MAX_LEVEL}",
             qq_f()]
    card = {
        "名称": name, "稀有度": rarity, "稀有度名": rl, "五行": elem,
        "等级": 1,
        "attrs": [("五行", f"{em}{elem}"), ("等级上限", f"Lv.{PET_MAX_LEVEL}")],
        "段落": [
            f"被动：{' / '.join(ELEMENT_PASSIVES.get(elem, []))}",
            f"主动：{ELEMENT_ACTIVE.get(elem, '')}",
            "（图鉴信息，你还没有这只灵宠）",
        ],
        "页脚": "灵宠图鉴",
    }
    art = get_pet_image_cached({"名称": name})
    if not art:
        try:
            art = await asyncio.to_thread(get_pet_image, {"名称": name})
        except Exception:  # noqa: BLE001 抓不到就画占位
            art = None

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}},
            {"type": "image", "data": {
                "file": "file:///" + str(art).replace("\\", "/") if art else "",
                "pet": card}}]


async def pet_detail_segs(user_key, pet):
    from plugins.pet_data import pet_stats_of, pet_passive_of
    rc = RARITY_COLOR.get(pet.get("稀有度"), "")
    rl = RARITY_LABEL.get(pet.get("稀有度"), pet.get("稀有度", ""))
    em = ELEMENT_EMOJI.get(pet.get("五行"), "")
    lines = [qq_t("灵宠详情"), ""]
    lines.append(f"{rc}{rl}｜{em}{pet.get('五行')}｜{pet.get('名称')} Lv.{pet.get('等级', 1)}")
    stats = pet_stats_of(pet)
    if stats:
        lines.append("📊 属性：" + "、".join(f"{k}+{v}" for k, v in stats.items()))
    else:
        lines.append("📊 属性：无（效果型灵宠）")
    pname, pval = pet_passive_of(pet)
    lines.append(f"🌀 被动：{pname}（{pval * 100:.1f}%）")
    lines.append(f"⚔️ 主动：{pet.get('主动', '')}（倍率 ×{pet.get('主动倍率', 1)}）")
    lines.append(f"🔒 突破：{pet.get('突破', 0)}　等级上限：Lv.{_pet_level_cap(pet)}")
    lines.append(qq_f())
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]
    segs.append(await _pet_image_seg(pet))
    return segs
