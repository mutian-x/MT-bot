# -*- coding: utf-8 -*-
"""限时增益：每天一种，当天生效、跨天失效

- 售卖入口统一在【特供商店】10 号位（见 shop.py）
- 本模块只保留增益数据与状态查询，不再提供单独的商店指令
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
