# -*- coding: utf-8 -*-
"""速度机制：先手 / 闪避 / 连击

速度不再是展示数字：双方速度差越大，
  - 先手率：抢在对手前面出手（先手方多一次抢攻）
  - 闪避率：躲开对手的攻击
  - 连击率：一次出手打两下
世界 BOSS 的 BOSS 永远拿不到先手（玩家先手），但闪避 / 连击照常生效。
"""
from bot import *  # noqa: F401,F403

FIRST_CAP = 0.65      # 先手率上限
DODGE_CAP = 0.35      # 闪避率上限
COMBO_CAP = 0.30      # 连击率上限


def edges(fast, slow, allow_first=True):
    """按速度差算出 (先手率, 闪避率, 连击率)。fast 是速度高的一方。"""
    gap = max(0.0, float(fast or 0) - float(slow or 0))
    first = min(FIRST_CAP, gap / 260.0) if allow_first else 0.0
    dodge = min(DODGE_CAP, gap / 420.0)
    combo = min(COMBO_CAP, gap / 320.0)
    return first, dodge, combo
