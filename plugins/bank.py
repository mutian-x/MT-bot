# -*- coding: utf-8 -*-
"""银行系统：定期存款 + 信用贷款 + 信用榜 / 战力榜

规则（与用户 m02375 的决定一致）：
- 只有定期存款，没有活期：期限 7 天（日息 2%）或 14 天（日息 2.5%），
  单利计算，利息向下取整（不足 1 的零头直接舍去）。
- 定期未到期不能取出，到期后需要手动发【取款】领取本息。
- 贷款：日息分档（本金 <1 钻石 5%/天，1~10 钻石 3%/天，≥10 钻石 2%/天），
  期限 7 / 15 天，可提前还清、可部分还款（`还债 1000`）；
  利息按实际持有天数计算（当天还 0 利息，最多不超过约定期限）。
  额度 = min(信用 × 1 钻石, 手头资产 × 50%)，最低保底 1 钻石；
  即信用 1 的新人也能借 1 钻石，信用上限 200（最多 200 钻石）。
- 贷款期间禁止赠送、禁止用市场（防止转移资产）。
- 到期（含 1 天宽限）还不上：先扣定期（强制解冻），再扣手头钻石/金币/铜币；
  仍不够就把装备按估价×1.2 挂到市场（1~20 钻石，成交款充公，不返还本人），
  剩余部分**记成欠款不豁免**：之后每次发指令自动从现金扣 30% 抵债，
  信用清零并按欠款金额封禁贷款 10~20 天（黑户，不进黑名单），还清即解除。
- 信用：初始 1，还清时按本金给 `+min(本金/10000, 50)`，
  提前还清 ×1.2、按期 ×1.0、逾期 ×0.5（借款不足 1 钻石不涨），
  存款利息每攒满 1 钻石 +1（最多 +3），信用上限 200；黑户期满后回到 1。
"""
import asyncio
import datetime
import math

import bot
from bot import (
    call_api, group_online, init_user, logger, parse_amount, rank_card, save_data, today_str,
    user_data, zc_command, zz_command,
)
from plugins.shop import market_load, market_save
from plugins.weapon import (
    EQUIPMENT, QUALITY_MULT, power, remove_equipment, split_key,
    bt_level, reforge_of,
)
from qq_emoji import e as qq_e, title as qq_t, footer as qq_f  # QQ 小表情符号（面板装饰）

# 存款期限 -> 日息
DEPOSIT_RATE = {7: 0.02, 14: 0.025}
# 贷款
LOAN_RATE = 0.03
LOAN_TERMS = (7, 15)
LOAN_MIN = 100          # 最小借款（铜币）
CREDIT_INIT = 1
CREDIT_MAX = 1000              # 信用上限（= 最多 1000 钻石额度，实际还受资产约束）
CREDIT_REPAY_BONUS = 5
CREDIT_MIN_PRINCIPAL = 10000   # 借到 1 钻石才开始积累信用
CREDIT_PER_DIAMOND = 1         # 每 1 钻石本金 +1 信用
CREDIT_LOAN_MAX_GAIN = 20      # 单笔贷款最高 +20 信用
CREDIT_LOAN_PER_POINT = 10000  # 1 信用 = 1 钻石额度
CREDIT_LOAN_FLOOR = 10000      # 额度保底 1 钻石（新人也能借）
CREDIT_EARLY_BONUS = 1.2       # 提前还清：信用 ×1.2
CREDIT_LATE_FACTOR = 0.5       # 逾期还清：信用 ×0.5
CREDIT_INTEREST_MAX = 3
DEBT_RATE = 0.30               # 欠债期间每次指令从现金扣 30% 抵债
GRACE_DAYS = 1                 # 到期后宽限天数
# 大额优惠：本金越大日息越低
LOAN_RATE_TIERS = ((10000, 0.05), (100000, 0.03), (None, 0.02))
DEPOSIT_SLOTS = 5
BLACK_MIN_DAYS = 10
BLACK_MAX_DAYS = 20

RATE = {"铜币": 1, "金币": 100, "钻石": 10000}
CURRENCIES = ("铜币", "金币", "钻石")
CHECK_INTERVAL = 1800


# ============ 基础工具 ============
def _after(day_str, days):
    try:
        d = datetime.date.fromisoformat(day_str)
    except ValueError:
        d = datetime.date.today()
    return (d + datetime.timedelta(days=int(days))).isoformat()


def _days_left(day_str):
    try:
        d = datetime.date.fromisoformat(day_str)
    except ValueError:
        return 0
    return (d - datetime.date.fromisoformat(today_str())).days


def _pct(rate):
    return f"{rate * 100:g}%"


def ensure_bank(user):
    """补齐银行字段，并把老存档的 存款铜币/金币/钻石 迁成 7 天定期"""
    b = user.get("银行")
    if not isinstance(b, dict):
        b = {}
    b.setdefault("信用", CREDIT_INIT)
    b.setdefault("存款", [])
    b.setdefault("贷款", None)
    b.setdefault("黑户到期", "")
    b.setdefault("违约次数", 0)
    b.setdefault("利息累计", 0)
    b.setdefault("利息信用", 0)
    if not isinstance(b.get("存款"), list):
        b["存款"] = []
    # 老存档迁移：老字段里的钱不能凭空消失
    for cur in CURRENCIES:
        try:
            old = int(user.get(f"存款{cur}", 0) or 0)
        except (TypeError, ValueError):
            old = 0
        if old > 0:
            if len(b["存款"]) < DEPOSIT_SLOTS:
                b["存款"].append(_make_deposit(cur, old, 7))
            else:
                # 存单位不够就退回现金，既不让钱消失，也不突破 5 笔上限
                user[cur] = int(user.get(cur, 0) or 0) + old
            user[f"存款{cur}"] = 0
    user["银行"] = b
    _refresh_credit(user)
    return b


def _refresh_credit(user):
    b = user["银行"]
    end = b.get("黑户到期") or ""
    if end and today_str() > end:
        b["黑户到期"] = ""
        if int(b.get("信用", 0) or 0) <= 0:
            b["信用"] = CREDIT_INIT


def in_black(user):
    b = ensure_bank(user)
    end = b.get("黑户到期") or ""
    return bool(end) and today_str() <= end


def black_days_left(user):
    end = user.get("银行", {}).get("黑户到期") or ""
    return max(0, _days_left(end) + 1) if end else 0


def loan_active(user):
    """其它插件判断是否要禁用赠送/市场

    贷款没还清、或违约后还有欠款挂账，都算「欠债中」——
    否则违约后被强平的那一刻起，就能把资产全部转走。
    """
    b = ensure_bank(user)
    return b.get("贷款") is not None or int(b.get("欠款", 0) or 0) > 0


def credit(user):
    return int(ensure_bank(user).get("信用", 0) or 0)


def net_worth(user):
    """手头总资产（现金 + 存款本金），用来给贷款额度封顶"""
    b = ensure_bank(user)
    total = (int(user.get("铜币", 0) or 0)
             + int(user.get("金币", 0) or 0) * 100
             + int(user.get("钻石", 0) or 0) * 10000)
    for dep in b.get("存款") or []:
        total += int(dep.get("本金", 0) or 0)
    return total


def loan_cap(user):
    """额度 = min(信用 × 1 钻石, 手头资产 × 50%)，最低保底 1 钻石

    信用决定「信用额度」，资产决定「实际能借」——防止空号借满跑路。
    """
    by_credit = max(0, credit(user)) * CREDIT_LOAN_PER_POINT
    by_assets = max(CREDIT_LOAN_FLOOR, net_worth(user) // 2)
    return min(by_credit, by_assets)


def _held_days(day_str):
    """借款日到今天过了几天"""
    try:
        d = datetime.date.fromisoformat(day_str)
    except ValueError:
        return 0
    return max(0, (datetime.date.fromisoformat(today_str()) - d).days)


def loan_rate_for(principal):
    """按本金档位取日息：借得越多越便宜"""
    for limit, rate in LOAN_RATE_TIERS:
        if limit is None or int(principal) < limit:
            return rate
    return LOAN_RATE


def _repay_credit_gain(loan, bank=None):
    """还清时的信用增益：按本金给，提前还加权、逾期打折

    当天借当天还不涨（否则零利息刷信用）；同一自然日只认第一笔（防反复借还）。
    """
    principal = int(loan.get("本金", 0))
    if principal < CREDIT_MIN_PRINCIPAL:
        return 0
    held = _held_days(loan.get("借款日", ""))
    if held < 1:
        return 0
    days = int(loan.get("天数", 7))
    gain = int(principal / 10000 * CREDIT_PER_DIAMOND)
    gain = max(1, min(CREDIT_LOAN_MAX_GAIN, gain))
    if held * 2 <= days:
        gain = int(gain * CREDIT_EARLY_BONUS)
    elif held > days:
        gain = max(1, int(gain * CREDIT_LATE_FACTOR))
    gain = max(1, gain)
    if isinstance(bank, dict):
        today = today_str()
        if bank.get("信用日") == today:
            return 0          # 今天已经涨过一次，防止同日反复借还刷分
    return gain


def debt_of(user):
    """未清掉的欠款（违约挂账）"""
    return int(ensure_bank(user).get("欠款", 0) or 0)


def pay_debt(user, amount):
    """把一笔收入的一部分拿去还欠款，返回 (实际抵扣, 剩余欠款)"""
    b = ensure_bank(user)
    owed = int(b.get("欠款", 0) or 0)
    if owed <= 0 or amount <= 0:
        return 0, owed
    take = min(owed, amount)
    b["欠款"] = owed - take
    if b["欠款"] == 0:
        b["欠款"] = 0
        b["黑户到期"] = ""
        b["信用"] = max(int(b.get("信用", 0) or 0), CREDIT_INIT)
    return take, b["欠款"]


def collect_debt(user):
    """欠债期间每次指令：从现金里扣 30% 抵债，返回 (扣款, 剩余欠款)"""
    owed = debt_of(user)
    if owed <= 0:
        return 0, 0
    cash = int(user.get("铜币", 0) or 0)
    if cash <= 0:
        return 0, owed
    take = min(owed, max(1, int(cash * DEBT_RATE)))
    take = min(take, cash)
    user["铜币"] = cash - take
    paid, left = pay_debt(user, take)
    return paid, left


def loan_total(loan):
    """当前应还：利息按实际持有天数算，最多不超过约定期限

    部分还款时已付的利息记在「已付利息」里，这里只返回还没付的差额，
    否则每还一次都会从头重算全期利息，玩家会重复付息。
    """
    principal = int(loan.get("本金", 0))
    held = min(_held_days(loan.get("借款日", "")), int(loan.get("天数", 7)))
    interest = int(principal * float(loan.get("日息", LOAN_RATE)) * max(0, held))
    interest = max(0, interest - int(loan.get("已付利息", 0) or 0))
    return principal, interest, principal + interest


def loan_full_total(loan):
    """按满约定期限算的应还总额（借款时展示用）"""
    principal = int(loan.get("本金", 0))
    interest = int(principal * float(loan.get("日息", LOAN_RATE))
                   * int(loan.get("天数", 7)))
    return principal, interest, principal + interest


def _make_deposit(currency, amount, days):
    t = today_str()
    return {
        "货币": currency,
        "本金": int(amount),
        "天数": int(days),
        "日息": DEPOSIT_RATE[int(days)],
        "存入日": t,
        "到期日": _after(t, days),
        "提醒": False,
    }


def deposit_interest(entry):
    return int(int(entry["本金"]) * float(entry["日息"]) * int(entry["天数"]))


def deposit_value(entry):
    return int(entry["本金"]) * RATE.get(entry["货币"], 1)


def _matured(entry):
    return today_str() >= entry.get("到期日", "")


def liquid_copper(user):
    """可变现的铜币总额（含未到期定期，逾期会被强制解冻）"""
    b = ensure_bank(user)
    total = 0
    for d in b["存款"]:
        total += deposit_value(d)
    for cur in CURRENCIES:
        total += int(user.get(cur, 0) or 0) * RATE[cur]
    return total


def _refund(user, copper_amount):
    """把多扣的铜币按最大面额退回（找零）"""
    left = int(copper_amount)
    for cur in ("钻石", "金币", "铜币"):
        rate = RATE[cur]
        units = left // rate
        if units > 0:
            user[cur] = int(user.get(cur, 0) or 0) + units
            left -= units * rate
    return left


def _take_copper(user, need):
    """按 定期 -> 钻石 -> 金币 -> 铜币 凑钱，返回实际凑到的铜币数（多扣的会找零）"""
    b = ensure_bank(user)
    need = int(need)
    got = 0
    if need <= 0:
        return 0
    # 先动定期（强制解冻，快到期的先扣）
    for d in sorted(list(b["存款"]), key=lambda x: x.get("到期日", "")):
        if got >= need:
            break
        cur = d.get("货币", "铜币")
        rate = RATE.get(cur, 1)
        principal = int(d["本金"])
        rest = need - got
        if principal * rate <= rest:
            b["存款"].remove(d)
            got += principal * rate
            continue
        # 只取需要的那部分：向上取整，零头退回
        units = min(principal, int(math.ceil(rest / rate)))
        if units <= 0:
            continue
        d["本金"] = principal - units
        if int(d["本金"]) <= 0:
            b["存款"].remove(d)
        got += units * rate
        change = got - need
        if change > 0:
            _refund(user, change)
            got -= change
    # 再动手上货币
    for cur in ("钻石", "金币", "铜币"):
        if got >= need:
            break
        rate = RATE[cur]
        have = int(user.get(cur, 0) or 0)
        rest = need - got
        units = int(math.ceil(rest / rate)) if rate > 1 else rest
        units = min(have, units)
        if units <= 0:
            continue
        user[cur] = have - units
        got += units * rate
        change = got - need
        if change > 0:
            _refund(user, change)
            got -= change
    return got


def _add_interest_credit(user, copper):
    """存款利息按每 1 钻石给 1 点信用，最多 +3"""
    b = ensure_bank(user)
    b["利息累计"] = int(b.get("利息累计", 0)) + max(0, int(copper))
    milestone = min(CREDIT_INTEREST_MAX, b["利息累计"] // 10000)
    while int(b.get("利息信用", 0)) < milestone:
        b["利息信用"] = int(b.get("利息信用", 0)) + 1
        b["信用"] = min(CREDIT_MAX, int(b.get("信用", 0)) + 1)


# ============ 强制处置 ============
def _seize_equipment(group_key, user_key, user, need):
    """把装备按估价×1.2 挂市场抵债（1~20 钻石，成交款充公，不返还本人）"""
    listed = []
    if need <= 0:
        return listed
    bag = user.get("装备") or {}
    items = []
    for slot in ("武器", "盔甲", "饰品"):
        for key, cnt in (bag.get(slot) or {}).items():
            name, quality, plus = split_key(key)
            info = EQUIPMENT.get(name)
            if not info:
                continue
            base = int(info[5]) * RATE.get(info[6], 1)
            value = int(base * QUALITY_MULT.get(quality, 1.0) * (1 + 0.1 * int(plus)))
            for _ in range(int(cnt)):
                items.append((value, slot, key, name, quality, plus))
    items.sort(key=lambda x: -x[0])

    market = market_load()
    covered = 0
    for value, slot, key, name, quality, plus in items:
        if covered >= need:
            break
        bag_slot = user.get("装备", {}).get(slot) or {}
        before = int(bag_slot.get(key, 0))
        if before <= 0:
            continue
        extra_bt = bt_level(user, slot, key)
        extra_rf = reforge_of(user, slot, key)
        from plugins.weapon import _enchant_key_of, _enchant_map, _spirit_map, spirit_bound
        if spirit_bound(user, slot, key):
            # 当前生效中的器灵不没收（玩家辛苦蕴养的装备不能因一次违约就没了）
            continue
        if _enchant_key_of(user, key):
            # 装备被没收，器灵随之消失，避免留下幽灵数据
            _enchant_map(user).pop(slot, None)
            _spirit_map(user).pop(slot, None)
        remove_equipment(user, slot, key, 1)
        if int(bag_slot.get(key, 0)) >= before:
            continue
        diamonds = int(round(value / 10000 * 1.2))
        diamonds = max(1, min(20, diamonds))
        entry = {
            "群": str(group_key), "卖家": str(user_key), "卖家昵称": "银行没收",
            "名称": name, "类型": "装备", "品质": quality, "强化": int(plus),
            "价格": diamonds * 10000, "银行回收": True,
            "突破": extra_bt, "洗练": extra_rf,
        }
        # 编号取本群最小空缺（编号只在群内唯一）
        used_ids = {int(m.get("id", 0)) for m in market
                    if str(m.get("群")) == str(group_key)}
        new_id = 1
        while new_id in used_ids:
            new_id += 1
        entry["id"] = new_id
        market.append(entry)
        listed.append(entry)
        covered += value
    if listed:
        market_save(market)
    return listed


async def _notify(group_key, text):
    ws = bot.active_ws
    if ws is None:
        return
    if not group_online(group_key):
        return
    try:
        await call_api(ws, "send_group_msg", {
            "group_id": int(group_key),
            "message": [{"type": "text", "data": {"text": text}}],
        })
    except Exception:
        pass


def _settle_text(user_key, nick, res):
    lines = [
        "🏦 贷款到期处理",
        f"用户：{nick}（{user_key}）",
        f"应还：{res['total']} 铜币",
        f"已扣：{res['paid']} 铜币",
    ]
    if res.get("cleared"):
        lines.append(f"结果：已结清，信用 +{res.get('credit_gain', 0)}")
    else:
        if res.get("listed"):
            lines.append(f"处置：强制出售 {len(res['listed'])} 件装备抵债")
        lines.append(f"欠款：{res['residual']} 铜币（记账，之后收入自动扣 30% 抵债）")
        lines.append(f"结果：信用清零，{res['black_days']} 天内不能贷款；"
                     "还清欠款后自动解除")
    return "\n".join(lines)


async def settle_loan(group_key, user_key, user, nick="", notify=True):
    """到期结算：能扣就扣，扣不够就卖装备 + 欠款记账 + 黑户"""
    b = ensure_bank(user)
    loan = b.get("贷款")
    if not loan:
        return None
    principal, interest, total = loan_total(loan)
    paid = _take_copper(user, total)
    res = {"total": total, "paid": paid, "principal": principal, "interest": interest}
    if paid >= total:
        b["贷款"] = None
        gain = _repay_credit_gain(loan, b)
        if gain > 0:
            b["信用日"] = today_str()
        b["信用"] = min(CREDIT_MAX, credit(user) + gain)
        res["cleared"] = True
        res["credit_gain"] = gain
    else:
        residual = total - paid
        listed = _seize_equipment(group_key, user_key, user, residual)
        # 没收装备按估价×1.2 挂市场，这部分价值要冲抵欠款，否则等于「没收 + 全额挂账」双重受罚
        covered = sum(int(e.get("价格", 0) or 0) for e in (listed or []))
        residual = max(0, residual - covered)
        b["贷款"] = None
        b["信用"] = 0
        b["欠款"] = int(b.get("欠款", 0) or 0) + residual
        b["违约次数"] = int(b.get("违约次数", 0)) + 1
        days = min(BLACK_MAX_DAYS, BLACK_MIN_DAYS + math.ceil(residual / 10000))
        b["黑户到期"] = _after(today_str(), days)
        res.update({"cleared": False, "residual": residual,
                    "listed": listed, "black_days": days})
    # 结算会改 贷款/欠款/信用，并已把没收的装备写进市场，必须立刻落库，
    # 否则重启后用户侧回滚、市场那边却留着挂单，等于复制装备
    save_data(user_data)
    if notify:
        await _notify(group_key, _settle_text(user_key, nick or user.get("昵称", "未知"), res))
    return res


async def _maybe_settle(ctx, group_key, user_key, user):
    """发指令时顺手结算：先收欠款，再处理已逾期（含宽限期）的贷款"""
    b = ensure_bank(user)
    if debt_of(user) > 0:
        paid, left = collect_debt(user)
        if paid > 0:
            save_data(user_data)
            if left <= 0:
                await _notify(group_key, f"🏦 {user.get('昵称') or user_key} 已还清欠款，"
                                         "信用恢复，解除黑户")
    loan = b.get("贷款")
    if not loan:
        return None
    due = _after(loan.get("到期日", today_str()), GRACE_DAYS)
    if today_str() <= due:
        return None
    return await settle_loan(group_key, user_key, user, getattr(ctx, "nickname", ""))


def signin_reminder(user):
    """签到时提醒：贷款每天提醒，存款只在到期时提醒"""
    b = ensure_bank(user)
    parts = []
    loan = b.get("贷款")
    if loan:
        principal, interest, total = loan_total(loan)
        left = max(0, _days_left(loan.get("到期日", "")))
        parts.append(
            "\n🏦 贷款提醒\n"
            f"　需还：{total} 铜币\n"
            f"　到期：{loan.get('到期日')}（还剩 {left} 天）\n"
            "　还清前不能赠送、不能用市场\n"
        )
    matured = [d for d in b["存款"] if _matured(d)]
    if matured:
        parts.append(
            "\n🏦 定期到期\n"
            f"　{len(matured)} 笔可以取了\n"
            "　发【取款】领取本息\n"
        )
    if in_black(user):
        parts.append(
            "\n⛔ 黑户中\n"
            f"　还剩 {black_days_left(user)} 天不能贷款\n"
        )
    return "".join(parts)


async def bank_check_loop():
    """定时扫描：逾期贷款自动结算、定期到期提醒"""
    await asyncio.sleep(10)
    while True:
        try:
            changed = False
            for group_key in list(user_data.keys()):
                users = user_data.get(group_key) or {}
                for user_key in list(users.keys()):
                    user = users.get(user_key)
                    if not isinstance(user, dict):
                        continue
                    b = ensure_bank(user)
                    loan = b.get("贷款")
                    # 和玩家指令路径保持一致：到期日 + 宽限天才强平，别在到期次日凌晨就动手
                    if loan and today_str() > _after(loan.get("到期日", today_str()),
                                                     GRACE_DAYS):
                        await settle_loan(group_key, str(user_key), user,
                                          user.get("昵称", "未知"))
                        changed = True
                    for dep in b["存款"]:
                        if not _matured(dep) or dep.get("提醒"):
                            continue
                        dep["提醒"] = True
                        changed = True
                        await _notify(group_key, (
                            "🏦 定期到期提醒\n"
                            f"用户：{user.get('昵称', '未知')}\n\n"
                            f"{dep['本金']} {dep['货币']}（{dep['天数']} 天）已到期\n"
                            "发【取款】领取本息"))
            if changed:
                save_data(user_data)
        except Exception as e:
            logger.warning(f"[银行] 逾期检查失败：{type(e).__name__}: {e}")
        await asyncio.sleep(CHECK_INTERVAL)


# ============ 面板 ============
@zc_command("银行", "银行系统", "我的银行", "查看存款")
async def bank_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    await _maybe_settle(ctx, group_key, user_key, user)
    b = ensure_bank(user)
    cap = loan_cap(user)
    lines = [
        qq_t("银行系统"),
        f"♡ 昵称：{ctx.nickname}",
        f"💳 信用：{b['信用']}",
        f"🏦 额度：{cap}铜币（{cap // 10000}钻石）",
    ]
    if in_black(user):
        lines.append(f"⛔ 黑户：剩 {black_days_left(user)} 天")
    owed = debt_of(user)
    if owed > 0:
        lines.append(f"⚠️ 违约欠款：{owed:,} 铜币（每次指令扣现金 30% 抵债）")
    lines += [
        "",
        "♪ " + qq_e("变色钻石") + "手上货币",
        f"铜币：{user.get('铜币', 0)}",
        f"金币：{user.get('金币', 0)}",
        f"钻石：{user.get('钻石', 0)}",
        "",
    ]
    deposits = b["存款"]
    lines.append(f"📄 定期存款（{len(deposits)}/{DEPOSIT_SLOTS}笔）")
    if not deposits:
        lines.append("　暂无")
    for i, d in enumerate(deposits, 1):
        interest = deposit_interest(d)
        state = "✅已到期" if _matured(d) else f"🔒剩 {_days_left(d['到期日'])} 天"
        lines.append(f"{i}) {d['本金']}{d['货币']} {d['天数']}天")
        lines.append(f"　到期 {d['到期日']} {state}")
    lines.append("")
    loan = b.get("贷款")
    lines.append("🏦 贷款")
    if not loan:
        lines.append("　无")
    else:
        principal, interest, total = loan_full_total(loan)
        left = _days_left(loan.get("到期日", ""))
        held = min(_held_days(loan.get("借款日", "")), int(loan.get("天数", 7)))
        now_total = loan_total(loan)[2]
        lines.append(f"　本金：{principal}铜币")
        lines.append(f"　日息：{_pct(loan.get('日息', LOAN_RATE))} {loan.get('天数')}天")
        lines.append(f"　还剩：{max(0, left)}天 当前需还{now_total}铜币")
        lines.append(f"　（已持有{held}天，满期{total}铜币）")
        lines.append("　⚠️ 未还清不能赠送/市场")
    lines += [
        "",
        qq_f(),
        "💡 使用说明:",
        "存款 <数量> <铜币/金币/钻石> <7或14>",
        "取款 / 取款 <序号>",
        "贷款 <数量> <铜币/金币/钻石> <7或15>",
        "还债 / 还债 <数量>（先息后本）",
        "兑换 <数量> 金币/钻石：升级 110:1",
        "兑换 <数量> 铜币：降级 1:100",
        "换回 <数量> 金币：钻石降级换金",
    ]
    return "\n".join(lines)


@zc_command("信用", "我的信用", "信用分")
async def credit_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    b = ensure_bank(user)
    cap = loan_cap(user)
    lines = [
        qq_t("信用记录"),
        f"♡ 昵称：{ctx.nickname}",
        f"💳 信用：{b['信用']}",
        "",
        f"🏦 额度：{cap}铜币（{cap // 10000}钻石）",
        f"违约次数：{int(b.get('违约次数', 0))}",
    ]
    if in_black(user):
        lines.append(f"⛔ 黑户：剩 {black_days_left(user)} 天")
    else:
        lines.append("状态：正常")
    lines += [
        "",
        qq_f(),
        "💡 按时还款、存款到期取款",
        "　都能慢慢攒信用",
        "　逾期：扣资产、没收装备",
    ]
    return "\n".join(lines)


# ============ 存款 / 取款 ============
@zz_command(r"^存款\s*(\S+)\s*(铜币|金币|钻石)\s*(\d+)?\s*天?\s*$")
async def deposit(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    # 数量支持 全部/一半
    num = parse_amount(ctx.match.group(1))
    currency = ctx.match.group(2)
    days = int(ctx.match.group(3)) if ctx.match.group(3) else 7

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    have = int(user.get(currency, 0) or 0)
    if num == -1:
        num = have
    elif num == -2:
        num = max(1, have // 2)

    if num <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n数量必须大于0"}}]
    if days not in DEPOSIT_RATE:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n存款期限只能是 7 天或 14 天\n"
                    "例：存款 100 金币 7")}}]

    await _maybe_settle(ctx, group_key, user_key, user)
    b = ensure_bank(user)

    if len(b["存款"]) >= DEPOSIT_SLOTS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n定期存单已满（最多 {DEPOSIT_SLOTS} 笔）\n先发【取款】把到期的取出来")}}]
    if int(user.get(currency, 0) or 0) < num:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{currency}不足！\n你拥有：{user.get(currency, 0)}")}}]

    user[currency] = int(user[currency]) - num
    d = _make_deposit(currency, num, days)
    b["存款"].append(d)
    save_data(user_data)
    interest = deposit_interest(d)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 存入成功\n"
                f"金额：{num} {currency}\n"
                f"期限：{days} 天　日息：{_pct(d['日息'])}\n"
                f"到期日：{d['到期日']}\n"
                f"到期可得：{num + interest} {currency}（利息 {interest}）\n"
                f"手上{currency}：{user[currency]}\n"
                f"⚠️ 未到期不能取出")}}]


@zz_command(r"^取款\s*(\d+)?\s*$")
async def withdraw(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    await _maybe_settle(ctx, group_key, user_key, user)
    b = ensure_bank(user)

    if not b["存款"]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你还没有定期存款"}}]

    raw = ctx.match.group(1)
    targets = []
    if raw is None:
        targets = [d for d in b["存款"] if _matured(d)]
        if not targets:
            first = min(b["存款"], key=lambda x: x.get("到期日", ""))
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n还没有到期的定期存款\n"
                        f"最近一笔 {first['到期日']} 到期（还剩 {_days_left(first['到期日'])} 天）")}}]
    else:
        idx = int(raw)
        if idx < 1 or idx > len(b["存款"]):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n没有第 {idx} 笔存单\n你现在有 {len(b['存款'])} 笔")}}]
        d = b["存款"][idx - 1]
        if not _matured(d):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n这笔定期还没到期\n"
                        f"到期日：{d['到期日']}（还剩 {_days_left(d['到期日'])} 天）\n"
                        f"未到期不能取出")}}]
        targets = [d]

    lines = ["\n✅ 取款成功"]
    receipt_rows = []
    by_cur = {}
    for d in targets:
        currency = d["货币"]
        principal = int(d["本金"])
        interest = deposit_interest(d)
        got = principal + interest
        user[currency] = int(user.get(currency, 0) or 0) + got
        _add_interest_credit(user, interest * RATE[currency])
        b["存款"].remove(d)
        lines.append(f"{principal} {currency} × {d['天数']} 天")
        lines.append(f"　本金 {principal}　利息 {interest}")
        lines.append(f"　到账 {got} {currency}")
        receipt_rows.append((f"{principal} {currency} × {d['天数']} 天",
                             f"+{got} {currency}"))
        by_cur[currency] = by_cur.get(currency, 0) + got
    save_data(user_data)
    # 一次取多笔可能是不同币种，不能直接把数字相加当成一种货币
    if len(by_cur) == 1:
        cur, amt = next(iter(by_cur.items()))
        amount_text, unit_text = f"+{amt}", f"{cur}（本金 + 利息）"
    else:
        amount_text, unit_text = "见明细", "多币种（本金 + 利息）"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}},
            {"type": "image", "data": {"receipt_card": {
                "标题": "取 款 凭 条",
                "副标题": f"{today_str()} · 定期到期提取",
                "金额": amount_text,
                "单位": unit_text,
                "明细": receipt_rows,
                "备注": f"共取出 {len(receipt_rows)} 笔定期，利息已按存期结算并计入信用。",
                "页脚": "穆天银行 · 本凭条仅供参考",
            }}}]


# ============ 贷款 / 还债 ============
@zz_command(r"^贷款\s*(\d+)\s*(铜币|金币|钻石)\s*(\d+)?\s*天?\s*$")
async def take_loan(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    num = int(ctx.match.group(1))
    currency = ctx.match.group(2)
    days = int(ctx.match.group(3)) if ctx.match.group(3) else 7

    if num <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n数量必须大于0"}}]
    if days not in LOAN_TERMS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n贷款期限只能是 7 天或 15 天\n"
                    "例：贷款 1 钻石 7")}}]

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    await _maybe_settle(ctx, group_key, user_key, user)
    b = ensure_bank(user)

    if b.get("贷款"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你还有一笔贷款没还清\n"
                    f"需还：{loan_total(b['贷款'])[2]} 铜币\n"
                    f"先发【还债】")}}]
    if in_black(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n⛔ 你在黑户期，不能贷款\n"
                    f"还剩 {black_days_left(user)} 天")}}]
    owed = debt_of(user)
    if owed > 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n⛔ 你还有 {owed:,} 铜币违约欠款没还清\n"
                    f"每次发指令会自动从现金扣 30% 抵债\n"
                    f"还清后才能再借")}}]

    amount = num * RATE[currency]
    if amount < LOAN_MIN:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n借款金额太少（最少 {LOAN_MIN} 铜币 = 1 金币）")}}]

    cap = loan_cap(user)
    if amount > cap:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n❌ 信用值不足\n"
                    "借不了这么多")}}]

    user[currency] = int(user.get(currency, 0) or 0) + num
    rate = loan_rate_for(amount)
    loan = {
        "本金": amount, "货币": currency, "金额": num, "天数": days,
        "日息": rate, "借款日": today_str(),
        "到期日": _after(today_str(), days), "群": str(group_key),
    }
    b["贷款"] = loan
    save_data(user_data)
    principal, interest, total = loan_full_total(loan)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 放款成功\n"
                f"到账：{num} {currency}\n"
                f"本金：{principal} 铜币\n"
                f"日息：{_pct(rate)}　期限：{days} 天\n"
                f"到期日：{loan['到期日']}\n"
                f"满期需还：{total} 铜币（利息 {interest}）\n"
                f"⚠️ 提前还清只按实际持有天数收息\n"
                f"⚠️ 未还清前不能赠送、市场、PVP、押注\n\n"
                f"💡 到期可以用铜币还\n"
                f"　1 金币 = 100 铜币\n"
                f"　发【还债】自动扣 / 【还债 1000】部分还")}},
            {"type": "image", "data": {"receipt_card": {
                "标题": "放 款 凭 条",
                "副标题": f"{today_str()} · 信用贷款",
                "金额": f"+{num}",
                "单位": f"{currency} 已到账",
                "明细": [
                    ("本金", f"{principal} 铜币"),
                    ("日息", _pct(rate)),
                    ("期限", f"{days} 天"),
                    ("到期日", str(loan["到期日"])),
                    ("满期应还", f"{total} 铜币"),
                ],
                "备注": f"提前还清只按实际持有天数收息（利息上限 {interest} 铜币）；"
                        "未还清前不能赠送、市场、PVP、押注。",
                "页脚": "穆天银行 · 逾期会记账并从收入扣 30% 抵债",
            }}}]


@zz_command(r"^(?:还债|还贷款|还款|还清贷款)(?:\s*(\d+))?\s*$")
async def repay_loan(ctx):
    """还债 / 还债 1000：不带数字全额结清，带数字先还这么多"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    b = ensure_bank(user)
    want = int(ctx.match.group(1)) if ctx.match and ctx.match.group(1) else 0

    owed = debt_of(user)
    if owed > 0 and not b.get("贷款"):
        have = liquid_copper(user)
        if have <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n你还有违约欠款 {owed:,} 铜币\n"
                        "现在没有可用资产，先攒点铜币再来")}}]
        pay = owed if want <= 0 else min(want, owed)
        paid = _take_copper(user, pay)
        got, left = pay_debt(user, paid)
        save_data(user_data)
        if left <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n✅ 欠款已还清\n\n"
                        f"本次还款：{paid:,} 铜币\n"
                        "信用已恢复，黑户解除，可以继续贷款")}}]
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n已还欠款：{got:,} 铜币\n"
                    f"剩余欠款：{left:,} 铜币")}}]

    loan = b.get("贷款")
    if not loan:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你现在没有待还的贷款"}}]

    principal, interest, total = loan_total(loan)
    have = liquid_copper(user)
    need = total if want <= 0 or want >= total else want
    if have < need:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n还不起这笔{'贷款' if need >= total else '还款'}\n"
                    f"需还：{need} 铜币\n"
                    f"可用资产：{have} 铜币\n"
                    f"还差：{need - have} 铜币\n"
                    f"（到期会自动从定期和背包里扣）")}}]

    paid = _take_copper(user, need)
    if paid < need:
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n还不起这笔贷款\n"
                    f"需还：{need} 铜币\n"
                    f"只凑到：{paid} 铜币\n"
                    f"（到期会自动从定期和背包里扣）")}}]

    if paid < total:
        # 部分还款：先冲当前利息，剩下的冲本金
        interest_part = min(paid, interest)
        principal_part = max(0, paid - interest_part)
        if principal_part > 0:
            # 利息已付到「今天」，从今天起按新本金重新计息；
            # 否则下次会拿缩水后的本金回溯整段持有期，少收一大截利息
            loan["本金"] = max(0, principal - principal_part)
            loan["借款日"] = today_str()
            loan["已付利息"] = 0
        else:
            loan["已付利息"] = int(loan.get("已付利息", 0) or 0) + interest_part
        save_data(user_data)
        new_principal, new_interest, new_total = loan_total(loan)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n💰 部分还款\n\n"
                    f"本次还款：{paid:,} 铜币（利息 {interest_part:,} / 本金 {principal_part:,}）\n"
                    f"剩余本金：{new_principal:,} 铜币\n"
                    f"当前应还：{new_total:,} 铜币\n"
                    f"到期日不变：{loan.get('到期日')}")}}]
    b["贷款"] = None
    gain = _repay_credit_gain(loan, b)
    if gain > 0:
        b["信用日"] = today_str()
    b["信用"] = min(CREDIT_MAX, credit(user) + gain)
    save_data(user_data)
    credit_text = (f"信用：+{gain}" if gain > 0 else
                   "信用：不变（当天借还、借款不足1钻石，或今天已涨过）")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已还清\n\n"
                f"本金：{principal} 铜币\n"
                f"利息：{interest} 铜币\n"
                f"共扣：{paid} 铜币\n"
                f"{credit_text}\n\n"
                f"手上铜币：{user.get('铜币', 0)}")}},
            {"type": "image", "data": {"receipt_card": {
                "标题": "还 款 凭 条",
                "副标题": f"{today_str()} · 结清贷款",
                "金额": f"-{paid}",
                "单位": "铜币（本金 + 利息）",
                "明细": [
                    ("本金", f"{principal} 铜币"),
                    ("利息", f"{interest} 铜币"),
                    ("共扣", f"{paid} 铜币"),
                    ("信用", f"+{gain}" if gain > 0 else "不变"),
                ],
                "备注": "贷款已结清，之后可以正常赠送 / 市场 / PVP / 押注。",
                "页脚": f"穆天银行 · 手上铜币 {user.get('铜币', 0)}",
            }}}]


# ============ 榜单 ============
def _rank_name(group_key, qq, data):
    """榜单展示名，带上佩戴的成就称号"""
    from plugins.achievements import titled_name
    return titled_name(group_key, qq, data.get("昵称") or "未知")


def _rank_lines(title, rows, style="cards"):
    if not rows:
        return "本群暂无数据"
    clean = title.replace(">", "").replace("<", "").replace("=", "").strip() or "排行榜"
    return rank_card(clean, [(nick, extra) for nick, extra in rows[:10]],
                     subtitle=f"共 {len(rows)} 位用户参与", style=style)


@zc_command("战力榜", "战力排行")
async def rank_power(ctx):
    group_key = str(ctx.group_id)
    users = user_data.get(group_key) or {}
    rows = []
    for qq, data in users.items():
        if not isinstance(data, dict):
            continue
        try:
            p = int(power(data))
        except Exception:
            p = 0
        rows.append((p, _rank_name(group_key, qq, data)))
    rows.sort(reverse=True)
    out = [(nick, f"战力 {p}") for p, nick in rows]
    return _rank_lines(">===⚔️ 战力榜 Top 10 ===<", out, style="dark")
