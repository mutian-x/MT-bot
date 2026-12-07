# -*- coding: utf-8 -*-
"""词条百科

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403


_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

WIKI_MAX = 200          # 单群词条上限，防止群配置无限膨胀
WIKI_LIST_SHOW = 60     # 列表最多展示条数，其余引导用【查词条】

# ============ 词条百科管理 ============
@zz_command(r"^添加词条\s*(\S+)\s*([\s\S]+)$")
async def add_wiki(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]

    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n您没有权限哦~"}}]

    word = ctx.match.group(1).strip()
    content = ctx.match.group(2).strip()

    if len(word) > 20:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n词条名太长了，最多20个字"}}]
    if len(content) > 500:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n内容太长了，最多500字"}}]

    wiki = cfg.setdefault("词条", {})
    if word in wiki:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n词条【{word}】已存在！\n如需修改，请先删除再添加"}}]
    if len(wiki) >= WIKI_MAX:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n词条数量已达上限（{WIKI_MAX} 条）\n"
                    "先发【删除词条 名】清掉不用的再加")}}]

    wiki[word] = content
    save_group(group_config)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n 成功添加词条【{word}】"}}]


@zz_command(r"^删除词条\s*(\S+)$")
async def del_wiki(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]

    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n您没有权限哦~"}}]

    word = ctx.match.group(1).strip()
    wiki = cfg.setdefault("词条", {})

    if word not in wiki:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n词条【{word}】不存在"}}]

    del wiki[word]
    save_group(group_config)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n 成功删除词条【{word}】"}}]


# ============ 词条百科查询 ============
@zz_command(r"^查词条\s*(\S+)$")
async def query_wiki(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]

    word = ctx.match.group(1).strip()
    wiki = cfg.get("词条", {})

    if word not in wiki:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n未找到词条【{word}】\n发送【词条列表】查看已有词条"}}]

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n📖【{word}】\n\n{wiki[word]}"}}]


@zc_command("词条列表", "查看词条", "所有词条","词条百科")
async def list_wiki(ctx):
    group_key = str(ctx.group_id)
    cfg = group_config[group_key]
    wiki = cfg.get("词条", {})

    if not wiki:
        return "本群暂无词条哦~\n管理员可发送【添加词条 词条名 内容】来录入"

    words = sorted(wiki.keys())
    shown = words[:WIKI_LIST_SHOW]
    word_list = "、".join(shown)
    more = (f"\n…还有 {len(words) - len(shown)} 个未展示，直接发【查词条 词条名】"
            if len(words) > len(shown) else "")

    return [{"type": "text",
             "data": {"text": (
                 f"📚 本群共有 {len(words)} 个词条：\n{word_list}{more}\n\n"
                 "💡 发送【查词条 词条名】查看具体内容")}}]
