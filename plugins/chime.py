# -*- coding: utf-8 -*-
"""整点报时

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.pvp import settle_season, flush_pending_season_msgs  # noqa: E402
from plugins.festivals import festival_of  # noqa: E402


_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

# ============ 整点报时 ============
# 只在这些小时报时（白天）
CHIME_HOURS = range(8, 23)
CHIME_CHARACTER = "zh-CN-XiaoxiaoNeural"  # 8 号晓晓（TTS 音色名）
WEEKDAY_CN = ["一", "二", "三", "四", "五", "六", "日"]


def hourly_chime_text(now):
    """整点报时的文字消息"""
    if now.hour < 5:
        greet = "夜深了，早点睡"
    elif now.hour < 11:
        greet = "早上好，新的一天开始啦"
    elif now.hour < 14:
        greet = "中午好，记得好好吃饭"
    elif now.hour < 18:
        greet = "下午好，继续加油"
    elif now.hour < 22:
        greet = "晚上好，今天也辛苦啦"
    else:
        greet = "夜深了，注意休息"

    fest = festival_of(now.date())
    fest_line = (f"🎉 今天是【{fest}】，节日快乐！\n" if fest
                 else "🍀 今天没有节日，也是普通而珍贵的一天\n")

    return (
        "⏰ 整点报时 ⏰\n"
        "<<══════════\n"
        f"📅 {now.year}年{now.month}月{now.day}日 星期{WEEKDAY_CN[now.weekday()]}\n"
        f"🕗 北京时间 {now.hour:02d}:00\n"
        f"🌏 {greet}\n"
        f"{fest_line}"
        "<<══════════\n"
        "💬 愿这一刻的你，正在做喜欢的事"
    )


async def broadcast_hourly_chime(now):
    if bot.active_ws is None:
        return

    text_msg = hourly_chime_text(now)
    voice_text = random.choice(DAILY_SENTENCES)
    # 所有整点报时都在「北京时间 xx:00」后面插一张本地图（优先宽/方图）
    image_path = None
    try:
        from plugins import gallery
        picked = await asyncio.to_thread(
            gallery.pick, f"{today_str()}|{now.hour:02d}|chime", ("wide", "square"))
        image_path = picked[0] if picked else None
    except Exception:
        image_path = None
    # —— 今日要闻：当天没发过就发；12 点后才发出去算补发 ——
    today_key = now.strftime("%Y%m%d")
    news_titles = None
    hot_list = None
    need_news = any(
        gk.isdigit()
        and cfg.get("整点报时", "开") == "开"
        and cfg.get("今日要闻", "开") == "开"
        and cfg.get("_news_date") != today_key
        and group_online(gk)
        for gk, cfg in group_config.items()
    )
    if need_news:
        try:
            from plugins import apis
            news_titles = await asyncio.to_thread(apis.get_news, 12)
        except Exception:
            news_titles = None

    # —— 今日热榜：21 点发；错过 21 点的当天在后续整点补发 ——
    if now.hour >= 21:
        need_hot = any(
            gk.isdigit()
            and cfg.get("整点报时", "开") == "开"
            and cfg.get("今日热榜", "开") == "开"
            and cfg.get("_hot_date") != today_key
            and group_online(gk)
            for gk, cfg in group_config.items()
        )
        if need_hot:
            try:
                from plugins import apis
                hot_list = await asyncio.to_thread(apis.get_hot_list, 15)
            except Exception:
                hot_list = None

    # 是否有群需要渲染卡片图（整点报时图 开）
    need_card = any(
        gk.isdigit()
        and cfg.get("整点报时", "开") == "开"
        and cfg.get("整点报时图", "开") == "开"
        and group_online(gk)
        for gk, cfg in group_config.items()
    )

    card_path = None
    if need_card:
        try:
            from plugins import chime_card
            footer = get_hourly_sentence(now.strftime("%Y-%m-%d"), now.hour)
            card_path = await asyncio.to_thread(
                chime_card.render_from_text, text_msg, image_path, footer)
        except Exception as e:
            logger.warning(f"[报时] 卡片渲染失败：{type(e).__name__}: {e}")
            card_path = None

    # 卡片内容（整点报时图 开 时用）
    if card_path:
        card_content = [{
            "type": "image",
            "data": {"file": "file:///" + card_path.replace("\\", "/")}}]
    else:
        card_content = None

    # 文字+图片内容（整点报时图 关 或卡片失败时用）
    head, sep, tail = text_msg.partition("\n🌏 ")
    text_image_content = [{"type": "text", "data": {"text": head + "\n"}}]
    if image_path:
        text_image_content.append({
            "type": "image",
            "data": {"file": "file:///" + image_path.replace("\\", "/")}})
    if sep:
        text_image_content.append({"type": "text", "data": {"text": "\n🌏 " + tail}})

    # 今日要闻 / 今日热榜：都渲染成卡片（纯文字一条太占屏）
    hot_tag_emoji = {"热": "🔥", "新": "🆕", "沸": "💥", "爆": "💥"}
    news_content = hot_content = None
    if news_titles:
        news_content = [{"type": "image", "data": {"list_card": {
            "title": "今日要闻",
            "subtitle": now.strftime("%Y-%m-%d") + " · 60 秒读懂世界",
            "rows": [{"text": t} for t in news_titles],
            "footer": "每天 1 次，当天错过会在下一个整点补发",
        }}}]
    if hot_list:
        rows = []
        for item in hot_list:
            tag = hot_tag_emoji.get(str(item.get("hot") or ""), "")
            rows.append({"text": (tag + " " if tag else "") + item["title"]})
        hot_content = [{"type": "image", "data": {"list_card": {
            "title": "今日热榜",
            "subtitle": now.strftime("%Y-%m-%d") + " · 百度热搜",
            "rows": rows,
            "footer": "每天 21:00 推送，当天错过会在整点补发",
        }}}]

    # —— Steam 特惠：每天 12 点发；错过 12 点的当天在后续整点补发 ——
    steam_content = None
    if now.hour >= 12:
        need_steam = any(
            gk.isdigit()
            and cfg.get("整点报时", "开") == "开"
            and cfg.get("_steam_date") != today_key
            and group_online(gk)
            for gk, cfg in group_config.items()
        )
        if need_steam:
            try:
                from plugins import apis
                items = await asyncio.to_thread(apis.get_steam_specials, 10)
            except Exception:
                items = None
            if items:
                # 国区接口多数返回中文名，少数仍是英文；英文的补一个中文括号
                try:
                    zh_map = await asyncio.to_thread(
                        apis.translate_names, [it["名称"] for it in items])
                except Exception:
                    zh_map = {}
                rows = []
                for it in items:
                    name = it["名称"]
                    zh = (zh_map.get(name) or "").strip()
                    if zh and zh != name:
                        name = f"{name}（{zh}）"
                    price = (f"¥{it['现价']:.0f}" if it["现价"] >= 10
                             else f"¥{it['现价']:.1f}")
                    rows.append({"text": f"{name} ｜ {price} · -{it['折扣']}%"})
                steam_content = [{"type": "image", "data": {"list_card": {
                    "title": "Steam 特惠",
                    "subtitle": now.strftime("%Y-%m-%d") + " · 国区折扣",
                    "rows": rows,
                    "footer": "数据来自 Steam 商店，价格以商店页为准；错过 12 点会在整点补发",
                }}}]

    # 官方机器人接口自带频控，不再错峰等待

    for gk, cfg in list(group_config.items()):
        if not gk.isdigit():
            continue
        if cfg.get("整点报时", "开") != "开":
            continue
        if not group_online(gk):
            continue
        # 整点报时图 开：用卡片；关：用文字+图片
        use_card = cfg.get("整点报时图", "开") == "开"
        chime_content = card_content if (use_card and card_content) else text_image_content
        try:
            # 普通群消息（图文混排），不是合并转发
            await send_with_delay(bot.active_ws, {
                "action": "send_group_msg",
                "params": {"group_id": int(gk), "message": chime_content}
            })
            # 整点报时语音 开：发送语音；失败就把这句每日一言转成文字发出去
            if cfg.get("整点报时语音", "开") == "开":
                ok, res = await call_api(bot.active_ws, "send_group_ai_record", {
                    "group_id": int(gk),
                    "text": voice_text,
                    "character": CHIME_CHARACTER
                }, timeout=60)
                if not ok:
                    logger.warning(f"[报时] 群 {gk} 语音发送失败，改发文字：{res}")
                    await send_with_delay(bot.active_ws, {
                        "action": "send_group_msg",
                        "params": {
                            "group_id": int(gk),
                            "message": [{"type": "text",
                                         "data": {"text": f"🔈 {voice_text}"}}],
                        }
                    })
            # —— 今日要闻（开关开、今天还没发过；当天错过会补发）——
            if (news_content
                    and cfg.get("今日要闻", "开") == "开"
                    and cfg.get("_news_date") != today_key):
                await send_with_delay(bot.active_ws, {
                    "action": "send_group_msg",
                    "params": {"group_id": int(gk), "message": news_content},
                })
                cfg["_news_date"] = today_key
                save_group(group_config)
            # —— 今日热榜（21 点、开关开、今天还没发过）——
            if (hot_content
                    and cfg.get("今日热榜", "开") == "开"
                    and cfg.get("_hot_date") != today_key):
                await send_with_delay(bot.active_ws, {
                    "action": "send_group_msg",
                    "params": {"group_id": int(gk), "message": hot_content},
                })
                cfg["_hot_date"] = today_key
                save_group(group_config)
            # —— Steam 特惠（12 点后、每天每群一次，错过会补发）——
            if (steam_content
                    and cfg.get("_steam_date") != today_key):
                if await send_with_delay(bot.active_ws, {
                        "action": "send_group_msg",
                        "params": {"group_id": int(gk), "message": steam_content},
                }):
                    cfg["_steam_date"] = today_key
                    save_group(group_config)
        except ConnectionClosed:
            return
        except Exception as e:
            logger.warning(f"[报时] 群 {gk} 发送异常：{type(e).__name__}: {e}")


def cleanup_media_cache(hours=24):
    """清理 data/temp 与系统临时目录里过期的生成图/音频，返回删除数量"""
    import tempfile

    now = _t.time()
    removed = 0
    folders = [os.path.join(bot.BASE_DIR, "data", "temp")]
    for folder in folders:
        try:
            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                try:
                    if (os.path.isfile(path)
                            and now - os.path.getmtime(path) > hours * 3600):
                        os.remove(path)
                        removed += 1
                except OSError:
                    pass
        except OSError:
            pass
    try:
        for name in os.listdir(tempfile.gettempdir()):
            if not name.startswith(("000123_", "fortune_")):
                continue
            path = os.path.join(tempfile.gettempdir(), name)
            try:
                if (os.path.isfile(path)
                        and now - os.path.getmtime(path) > hours * 3600):
                    os.remove(path)
                    removed += 1
            except OSError:
                pass
    except OSError:
        pass
    # 音乐临时音频：0 点会单独清一次，这里再兜底一次，避免 0 点时机器人离线
    try:
        from plugins.fun import cleanup_music_temp
        removed += cleanup_music_temp()
    except Exception:
        pass
    return removed


async def hourly_chime_loop():
    """每 20 秒检查一次，整点（白天）触发一次播报"""
    last_key = ""
    last_flush_key = ""
    last_festival_day = ""
    last_cleanup_day = ""
    while True:
        try:
            now = datetime.now()
            # 节日 API：每天首次循环时刷新一次（失败静默，自动回退本地节日表）
            day_key = now.strftime("%Y%m%d")
            if day_key != last_festival_day:
                last_festival_day = day_key
                try:
                    from plugins import festivals
                    await festivals.refresh_holiday_cache_async(now.date())
                except Exception as e:
                    logger.warning(f"[节日] API 刷新异常：{type(e).__name__}: {e}")
            # 缓存图/音频：每天首次循环清一次（启动晚于 0 点也不会漏）
            if day_key != last_cleanup_day:
                last_cleanup_day = day_key
                try:
                    n = await asyncio.to_thread(cleanup_media_cache)
                    if n:
                        logger.info(f"[清理] 已清理 {n} 个过期缓存图/音频")
                except Exception as e:
                    logger.warning(f"[清理] 缓存图清理异常：{type(e).__name__}: {e}")
                # 市场：上架满 7 天未售出的挂单，0 点后自动回收给卖家
                try:
                    from plugins.shop import recall_all_expired_markets
                    n = await asyncio.to_thread(recall_all_expired_markets)
                    if n:
                        logger.info(f"[市场] 已回收 {n} 件超过 7 天未售出的挂单")
                except Exception as e:
                    logger.warning(f"[市场] 超时回收异常：{type(e).__name__}: {e}")
            # 约战超时提醒：每 20 秒检查一次，和报时开关无关
            try:
                from plugins.pvp import flush_expired_challenges
                await flush_expired_challenges()
            except Exception as e:
                logger.warning(f"[PVP] 超时提醒异常：{type(e).__name__}: {e}")
            # PVP 擂台回合超时：60 秒未出招自动「守」
            try:
                from plugins.arena import flush_arena
                await flush_arena()
            except Exception as e:
                logger.warning(f"[PVP擂台] 超时处理异常：{type(e).__name__}: {e}")
            # 世界事件：到点自动结算
            try:
                from plugins.boss import world_event_tick
                await world_event_tick()
            except Exception as e:
                logger.warning(f"[世界事件] 循环异常：{type(e).__name__}: {e}")
            # 红包超时检测：每到一个整点就做一次，和报时开关/时段无关
            if now.minute == 0:
                fkey = now.strftime("%Y%m%d%H")
                if fkey != last_flush_key:
                    last_flush_key = fkey
                    try:
                        from plugins.fun import flush_expired_packets
                        await flush_expired_packets()
                    except Exception as e:
                        logger.warning(f"[红包] 整点超时处理异常：{type(e).__name__}: {e}")
                    try:
                        from plugins.shop import flush_expired_purchases
                        await flush_expired_purchases()
                    except Exception as e:
                        logger.warning(f"[求购] 整点超时处理异常：{type(e).__name__}: {e}")
                    # 整点顺手做一次数据库备份（内部有 1 小时间隔保护，不会重复写）
                    try:
                        import dbstore as _db
                        await asyncio.to_thread(_db.maybe_backup)
                    except Exception as e:
                        logger.warning(f"[数据库] 整点备份异常：{type(e).__name__}: {e}")
                    # 0 点：清掉音乐系统残留的临时音频（只删 10 分钟前的，避免误删正在发的）
                    if now.hour == 0:
                        try:
                            from plugins.fun import cleanup_music_temp
                            n = await asyncio.to_thread(cleanup_music_temp)
                            if n:
                                logger.info(f"[清理] 已清理 {n} 个过期音乐临时文件")
                        except Exception as e:
                            logger.warning(f"[清理] 音乐临时文件清理异常：{type(e).__name__}: {e}")
            if now.minute == 0 and now.hour in CHIME_HOURS:
                key = now.strftime("%Y%m%d%H")
                if key != last_key:
                    last_key = key
                    logger.info(f"[报时] {now.strftime('%Y-%m-%d %H:00')} 开始播报")
                    # 整点播报前补发积压的赛季结算
                    try:
                        await flush_pending_season_msgs()
                    except Exception as e:
                        logger.warning(f"[赛季] 补发异常：{type(e).__name__}: {e}")
                    await broadcast_hourly_chime(now)
                    if now.weekday() == 0:
                        await settle_season()
                        try:
                            from plugins.economy import settle_rank_rewards
                            await settle_rank_rewards()
                        except Exception as e:
                            logger.warning(f"[榜单周奖] 结算异常：{type(e).__name__}: {e}")
        except Exception as e:
            logger.warning(f"[报时] 循环异常：{type(e).__name__}: {e}")
        await asyncio.sleep(20)


# ============ 整点报时（主人指令：立刻来一次） ============
@zc_command("整点报时")
async def chime_now(ctx):
    """主人专用：立刻在本群发一次报时（图片 + 语音），其他人发等于没发"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not is_master(cfg, user_key):
        return None  # 非主人：静默屏蔽，不提示
    if bot.active_ws is None:
        return "⏰ 机器人还没连上，稍后再试"

    now = datetime.now()
    text_msg = hourly_chime_text(now).replace(
        f"北京时间 {now.hour:02d}:00", f"北京时间 {now:%H:%M}")

    from plugins import chime_card, gallery
    picked = await asyncio.to_thread(
        gallery.pick, f"{today_str()}|{now.hour:02d}|manual", ("wide", "square"))
    image_path = picked[0] if picked else None

    content = None
    if cfg.get("整点报时图", "开") == "开":
        try:
            footer = get_hourly_sentence(now.strftime("%Y-%m-%d"), now.hour)
            card_path = await asyncio.to_thread(
                chime_card.render_from_text, text_msg, image_path, footer)
        except Exception as e:
            logger.warning(f"[报时] 手动报时卡片渲染失败：{type(e).__name__}: {e}")
            card_path = None
        if card_path:
            content = [{"type": "image",
                        "data": {"file": "file:///" + card_path.replace("\\", "/")}}]
    if not content:
        head, sep, tail = text_msg.partition("\n🌏 ")
        content = [{"type": "text", "data": {"text": head + "\n"}}]
        if image_path:
            content.append({"type": "image",
                            "data": {"file": "file:///" + image_path.replace("\\", "/")}})
        if sep:
            content.append({"type": "text", "data": {"text": "\n🌏 " + tail}})

    ok, res = await call_api(bot.active_ws, "send_group_msg",
                             {"group_id": int(ctx.group_id), "message": content})
    if not ok:
        return f"⏰ 报时发送失败：{res}"

    if cfg.get("整点报时语音", "开") == "开":
        vok, vres = await call_api(bot.active_ws, "send_group_ai_record", {
            "group_id": int(ctx.group_id),
            "text": random.choice(DAILY_SENTENCES),
            "character": CHIME_CHARACTER,
        }, timeout=60)
        if not vok:
            logger.warning(f"[报时] 手动报时语音失败：{vres}")
    return None
