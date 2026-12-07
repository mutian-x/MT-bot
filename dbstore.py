# -*- coding: utf-8 -*-
"""SQLite 存储层：数据从 data/*.json 迁到 data/bot.db

设计（混合结构）：
- users / groups：整份存档以 JSON 文本存在一列里，代码里 user["铜币"] += 1
  这类读写完全不用改，只换底层落盘方式；
- bottles / ops_log / market：真正的列式表，可以直接用 SQL 查询统计；
- meta：存 schema 版本、迁移时间等元信息。

所有写操作都在一个事务里完成；备份分层：
- bot.db.bak                最近一份（每小时）
- bot.db.YYYYMMDD_HH.bak    每小时，保留 7 天
- bot.db.daily_YYYYMMDD.bak 每天，保留 30 天
- bot.db.weekly_YYYYMMDD.bak  每周一，保留 12 份
- bot.db.monthly_YYYYMM.bak   每月 1 号，保留 12 份
- bot.db.manual_*.bak       手动快照，保留 30 份
- data/backups/daily_*.zip  每日冷备压缩包，保留 30 个
- data/backups/exports/*.zip 手动导出的包，只留最近 30 个
"""
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import zipfile

logger = logging.getLogger("mtbot")

_lock = threading.RLock()
_conn = None
_db_path = ""
_last_backup = 0.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    group_key  TEXT NOT NULL,
    user_key   TEXT NOT NULL,
    data       TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (group_key, user_key)
);

CREATE TABLE IF NOT EXISTS groups (
    group_key  TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS bottles (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    sender  TEXT NOT NULL,
    content TEXT NOT NULL,
    time    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ops_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    group_key TEXT NOT NULL,
    time      TEXT NOT NULL DEFAULT '',
    actor     TEXT NOT NULL DEFAULT '',
    action    TEXT NOT NULL DEFAULT '',
    target    TEXT NOT NULL DEFAULT '',
    detail    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ops_group ON ops_log(group_key, id);

CREATE TABLE IF NOT EXISTS market (
    id           INTEGER NOT NULL,
    group_key    TEXT NOT NULL,
    seller       TEXT NOT NULL DEFAULT '',
    seller_nick  TEXT NOT NULL DEFAULT '',
    name         TEXT NOT NULL DEFAULT '',
    type         TEXT NOT NULL DEFAULT '',
    quality      TEXT NOT NULL DEFAULT '',
    plus         INTEGER NOT NULL DEFAULT 0,
    price        INTEGER NOT NULL DEFAULT 0,
    bank_recycle INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT '',
    extra        TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (group_key, id)
);
CREATE INDEX IF NOT EXISTS idx_market_group ON market(group_key);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
"""

SCHEMA_VERSION = "3"


def _migrate(conn):
    """v1 -> v2：market 主键从全局自增 id 改为 (group_key, id)，群内编号可复用
    v2 -> v3：market 增加 extra 列，保存装备突破/洗练、灵宠数据、上架时间"""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='market'"
    ).fetchone()
    if row:
        pk_cols = [r[1] for r in conn.execute("PRAGMA table_info(market)") if r[5] > 0]
        # PRAGMA 按建表列顺序返回，复合主键会得到 ["id", "group_key"]，
        # 不能直接和 ["group_key", "id"] 比较，否则每次启动都会重建一次市场表
        if set(pk_cols) != {"group_key", "id"}:
            logger.info("[db] 迁移 market 表：主键改为 (group_key, id)")
            conn.execute("BEGIN")
            try:
                conn.execute("ALTER TABLE market RENAME TO market_old")
                conn.execute("""
                    CREATE TABLE market (
                        id           INTEGER NOT NULL,
                        group_key    TEXT NOT NULL,
                        seller       TEXT NOT NULL DEFAULT '',
                        seller_nick  TEXT NOT NULL DEFAULT '',
                        name         TEXT NOT NULL DEFAULT '',
                        type         TEXT NOT NULL DEFAULT '',
                        quality      TEXT NOT NULL DEFAULT '',
                        plus         INTEGER NOT NULL DEFAULT 0,
                        price        INTEGER NOT NULL DEFAULT 0,
                        bank_recycle INTEGER NOT NULL DEFAULT 0,
                        created_at   TEXT NOT NULL DEFAULT '',
                        extra        TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY (group_key, id)
                    )""")
                old_cols = [r[1] for r in conn.execute("PRAGMA table_info(market_old)")]
                # 不同年代的旧库缺的列不一样（比如没有 bank_recycle / created_at / extra），
                # 只搬运旧表真实存在的列，其余走新表默认值，避免老存档启动直接报错
                dest = ["id", "group_key", "seller", "seller_nick", "name", "type",
                        "quality", "plus", "price", "bank_recycle", "created_at", "extra"]
                cols = [c for c in dest if c in old_cols]
                if {"id", "group_key"} <= set(cols):
                    names = ", ".join(cols)
                    conn.execute(f"INSERT INTO market({names}) "
                                 f"SELECT {names} FROM market_old")
                else:
                    logger.warning("[db] 旧 market 表缺少 id/group_key，已跳过数据搬运")
                conn.execute("DROP TABLE market_old")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_market_group ON market(group_key)")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
    cols = [r[1] for r in conn.execute("PRAGMA table_info(market)")]
    if "extra" not in cols:
        logger.info("[db] 迁移 market 表：新增 extra 列")
        conn.execute("ALTER TABLE market ADD COLUMN extra TEXT NOT NULL DEFAULT ''")


# ============ 连接 ============
def init(path):
    """打开数据库并建表，重复调用无副作用"""
    global _conn, _db_path
    # 测试模式硬保护：MTBOT_TEST_MODE=1 时禁止连接生产库，防止测试污染真实数据
    if os.environ.get("MTBOT_TEST_MODE") == "1":
        base = os.path.basename(path)
        if base == "bot.db" and "mtbot_test_" not in path and "tmp" not in path.lower():
            raise RuntimeError(
                f"测试模式下禁止连接生产数据库路径: {path}\n"
                "请先在 import bot 之前 patch dbstore.init 指向临时库")
    with _lock:
        if _conn is not None and _db_path == path:
            return _conn
        _db_path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        _conn = sqlite3.connect(path, check_same_thread=False)
        _conn.isolation_level = None  # 手动控制事务
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.executescript(SCHEMA)
        _migrate(_conn)
    set_meta("schema_version", SCHEMA_VERSION)
    return _conn


def connection():
    return _conn


def close():
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def get_meta(key, default=""):
    with _lock:
        row = _conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(key, value):
    with _lock:
        _conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(key), str(value)),
        )


def _user_count(path):
    """读一个库文件里的用户行数（打不开返回 -1）"""
    tmp = f"{path}.cnt"
    try:
        shutil.copyfile(path, tmp)
        conn = sqlite3.connect(tmp)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 备份坏了就当没有
        return -1
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _backup_dir():
    folder = os.path.join(os.path.dirname(_db_path) or ".", "backups")
    os.makedirs(folder, exist_ok=True)
    return folder


def _manifest_path():
    return os.path.join(_backup_dir(), "manifest.json")


def _load_manifest():
    try:
        with open(_manifest_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_manifest(data):
    path = _manifest_path()
    tmp = path + ".tmp"
    # 顺手清掉已经被删除/清理掉的备份记录，避免清单越积越大
    try:
        alive = set(os.listdir(os.path.dirname(_db_path) or "."))
        data = {k: v for k, v in data.items() if k in alive}
    except OSError:
        pass
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception as e:
        logger.warning(f"[数据库] 备份清单写入失败：{e}")


def _backup_metrics(conn):
    """备份里的基础指标：玩家数 / 群数 / 货币总量（用于发现数据异常）"""
    users = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
    groups = int(conn.execute("SELECT COUNT(*) FROM groups").fetchone()[0])
    coins = {"铜币": 0, "金币": 0, "钻石": 0}
    for (blob,) in conn.execute("SELECT data FROM users"):
        try:
            u = json.loads(blob)
        except Exception:
            continue
        for k in coins:
            try:
                coins[k] += int(u.get(k, 0) or 0)
            except (TypeError, ValueError):
                pass
    return {"玩家数": users, "群数": groups,
            "铜币": coins["铜币"], "金币": coins["金币"], "钻石": coins["钻石"]}


def _snapshot(dst, kind, tag=""):
    """把当前库备份到 dst，并做完整性检查 + 记录指标"""
    with _lock:
        out = sqlite3.connect(dst)
        out.isolation_level = None
        try:
            _conn.backup(out)
            # 备份文件可能继承 WAL 标记，收尾时切回普通模式，避免留下 -wal/-shm 尾巴
            try:
                out.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            try:
                out.execute("PRAGMA journal_mode=DELETE")
            except sqlite3.Error:
                pass
        finally:
            out.close()
    # 清理 sqlite 附属文件，保证 .bak 是一个可以直接拿来用的单文件
    for suffix in ("-wal", "-shm", "-journal"):
        extra = dst + suffix
        if os.path.exists(extra):
            try:
                os.remove(extra)
            except OSError:
                pass
    info = {"时间": _now(), "类型": kind,
            "大小": os.path.getsize(dst), "完整": True}
    if tag:
        info["标签"] = tag
    try:
        chk = sqlite3.connect(dst)
        try:
            res = str(chk.execute("PRAGMA integrity_check").fetchone()[0]).lower()
            info["完整"] = (res == "ok")
            if info["完整"]:
                info.update(_backup_metrics(chk))
        finally:
            chk.close()
        if not info["完整"]:
            logger.warning(f"[数据库] 备份完整性检查失败：{os.path.basename(dst)}")
    except Exception as e:
        logger.warning(f"[数据库] 备份检查失败：{type(e).__name__}: {e}")
    manifest = _load_manifest()
    manifest[os.path.basename(dst)] = info
    _save_manifest(manifest)
    return info


def _is_backup_name(name):
    """是不是备份文件（含 .bak 与 .bak.guard_ 保护备份）"""
    base = os.path.basename(_db_path)
    if not name.startswith(base + "."):
        return False
    return name.endswith(".bak") or ".bak.guard_" in name


def _backup_kind(name):
    """按文件名判断备份类型（面板展示用）"""
    base = os.path.basename(_db_path)
    if not name.startswith(base + "."):
        return "其他"
    tail = name[len(base) + 1:]
    if ".guard_" in tail:
        return "保护"
    if tail == "bak":
        return "最近"
    if re.fullmatch(r"\d{8}_\d{2}\.bak", tail):
        return "每小时"
    if tail.startswith("daily_"):
        return "每日"
    if tail.startswith("weekly_"):
        return "每周"
    if tail.startswith("monthly_"):
        return "每月"
    if tail.startswith("manual_"):
        return "手动"
    if tail.startswith("migrate-"):
        return "迁移前"
    return "其他"


def list_backups(limit=0):
    """列出全部备份，按时间从新到旧；带清单里的玩家数/完整度"""
    folder = os.path.dirname(_db_path) or "."
    manifest = _load_manifest()
    items = []
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    for name in names:
        path = os.path.join(folder, name)
        if not _is_backup_name(name):
            continue
        if not os.path.isfile(path):
            continue
        try:
            size = os.path.getsize(path)
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        info = {"文件": name, "路径": path, "大小": size,
                "时间": time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)),
                "排序": mtime, "类型": _backup_kind(name)}
        info.update({k: v for k, v in (manifest.get(name) or {}).items()
                     if k in ("玩家数", "群数", "完整", "标签", "铜币", "金币", "钻石")})
        items.append(info)
    items.sort(key=lambda x: x["排序"], reverse=True)
    return items[:limit] if limit else items


def snapshot(tag="手动"):
    """立即整库快照（手动），返回备份信息"""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r"[^\w\u4e00-\u9fa5]", "", str(tag or ""))[:12]
    name = f"{os.path.basename(_db_path)}.manual_{stamp}"
    if safe:
        name += f"_{safe}"
    path = os.path.join(os.path.dirname(_db_path) or ".", name + ".bak")
    info = _snapshot(path, "手动", safe)
    info["文件"] = os.path.basename(path)
    _prune_named(r"\.manual_\d{8}_\d{6}", keep=30)
    return info


def verify_backup(name):
    """检查某个备份能不能正常打开（恢复演练用）"""
    path = _resolve_backup(name)
    if not path:
        return None
    info = {"文件": os.path.basename(path), "完整": False}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            res = str(conn.execute("PRAGMA integrity_check").fetchone()[0]).lower()
            info["完整"] = (res == "ok")
            info.update(_backup_metrics(conn))
        finally:
            conn.close()
    except Exception as e:
        info["错误"] = f"{type(e).__name__}: {e}"
    return info


def _resolve_backup(name):
    """把文件名/路径解析成 data 目录里真实存在的备份文件"""
    name = os.path.basename(str(name or "").strip())
    if not _is_backup_name(name):
        return None
    path = os.path.join(os.path.dirname(_db_path) or ".", name)
    return path if os.path.isfile(path) else None


def delete_backup(name):
    """删除指定备份（保护类/迁移类不允许删），返回释放的字节数"""
    path = _resolve_backup(name)
    if not path:
        return None
    kind = _backup_kind(os.path.basename(path))
    if kind in ("保护", "迁移前"):
        return -1
    size = os.path.getsize(path)
    os.remove(path)
    manifest = _load_manifest()
    if manifest.pop(os.path.basename(path), None) is not None:
        _save_manifest(manifest)
    return size


def export_backup(name):
    """把备份打包成 zip 放到 data/backups/exports/，返回 (路径, 大小)"""
    path = _resolve_backup(name)
    if not path:
        return None
    out_dir = os.path.join(_backup_dir(), "exports")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, os.path.basename(path) + ".zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(path, arcname=os.path.basename(path))
    _prune_zips(30)
    return out, os.path.getsize(out)


# ============ 回档 ============
def read_backup_user(name, group_key, user_key):
    """从备份里读某个玩家的存档，读不到返回 None"""
    path = _resolve_backup(name)
    if not path:
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT data FROM users WHERE group_key=? AND user_key=?",
                (str(group_key), str(user_key))).fetchone()
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"[数据库] 读取备份玩家失败：{type(e).__name__}: {e}")
        return None
    if not row:
        return None
    try:
        return json.loads(row[0])
    except (json.JSONDecodeError, TypeError):
        return None


def restore_user(name, group_key, user_key):
    """单人回档：把备份里这个玩家的整行写回当前库（其他人不受影响）

    Returns: (旧存档, 新存档)；失败返回 None
    """
    path = _resolve_backup(name)
    if not path:
        return None
    with _lock:
        try:
            src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                row = src.execute(
                    "SELECT data FROM users WHERE group_key=? AND user_key=?",
                    (str(group_key), str(user_key))).fetchone()
            finally:
                src.close()
        except Exception as e:
            logger.warning(f"[数据库] 回档读取失败：{type(e).__name__}: {e}")
            return None
        if not row:
            return None
        try:
            new_data = json.loads(row[0])
        except (json.JSONDecodeError, TypeError):
            return None
        old_row = _conn.execute(
            "SELECT data FROM users WHERE group_key=? AND user_key=?",
            (str(group_key), str(user_key))).fetchone()
        old_data = None
        if old_row:
            try:
                old_data = json.loads(old_row[0])
            except (json.JSONDecodeError, TypeError):
                old_data = None
        cur = _conn.cursor()
        cur.execute("BEGIN")
        try:
            cur.execute(
                "INSERT INTO users(group_key, user_key, data, updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(group_key, user_key) DO UPDATE SET "
                "data=excluded.data, updated_at=excluded.updated_at",
                (str(group_key), str(user_key),
                 json.dumps(new_data, ensure_ascii=False), _now()))
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
    maybe_backup()
    return old_data, new_data


def restore_database(name):
    """全服回档：先给当前数据留一份「回档前」快照，再用备份整库替换

    Returns: dict(备份, 回档前, 玩家数)；失败返回 None 或 {"错误": ...}
    """
    path = _resolve_backup(name)
    if not path:
        return None
    check = verify_backup(os.path.basename(path))
    if not check or not check.get("完整"):
        return {"错误": "这份备份打不开，已取消回档"}
    pre = snapshot("回档前")
    with _lock:
        close()
        for suffix in ("-wal", "-shm", "-journal"):
            extra = _db_path + suffix
            if os.path.exists(extra):
                try:
                    os.remove(extra)
                except OSError:
                    pass
        shutil.copy2(path, _db_path)
        init(_db_path)
    return {"备份": os.path.basename(path),
            "回档前": pre.get("文件", ""),
            "玩家数": check.get("玩家数", 0),
            "群数": check.get("群数", 0),
            "时间": check.get("时间", "")}


def backup_status():
    """备份整体状态：最近一次时间、距今年龄、数量、占用空间"""
    items = list_backups()
    folder = os.path.dirname(_db_path) or "."
    total = sum(i["大小"] for i in items)
    bdir = _backup_dir()
    zip_count = 0
    try:
        for f in os.listdir(bdir):
            if f.startswith("daily_") and f.endswith(".zip"):
                zip_count += 1
                total += os.path.getsize(os.path.join(bdir, f))
    except OSError:
        pass
    latest = items[0] if items else None
    age = (time.time() - latest["排序"]) / 60 if latest else None
    return {
        "最近": latest,
        "年龄分钟": age,
        "数量": len(items),
        "占用": total,
        "目录": folder,
        "每日压缩包": zip_count,
    }


def _prune_named(pattern, keep):
    """只清理文件名符合 pattern 的备份，保留最近 keep 份"""
    folder = os.path.dirname(_db_path) or "."
    base = os.path.basename(_db_path)
    try:
        files = []
        for f in os.listdir(folder):
            if not (f.startswith(base + ".") and f.endswith(".bak")):
                continue
            if re.search(pattern, f):
                files.append(os.path.join(folder, f))
        files.sort(key=os.path.getmtime)
        for old in files[:-keep]:
            os.remove(old)
    except Exception as e:
        logger.warning(f"[数据库] 清理旧备份失败：{type(e).__name__}: {e}")


def _prune_hourly_backups(keep=168):
    _prune_named(r"\.\d{8}_\d{2}\.bak$", keep)


def _prune_zips(keep=30):
    folder = _backup_dir()
    try:
        zips = sorted(f for f in os.listdir(folder)
                      if f.startswith("daily_") and f.endswith(".zip"))
        for old in zips[:-keep]:
            os.remove(os.path.join(folder, old))
        # 手动导出的包也只留最近 keep 个，避免越导越多把磁盘占满
        ex_dir = os.path.join(folder, "exports")
        if os.path.isdir(ex_dir):
            ex = sorted((f for f in os.listdir(ex_dir) if f.endswith(".zip")),
                        key=lambda f: os.path.getmtime(os.path.join(ex_dir, f)))
            for old in ex[:-keep]:
                os.remove(os.path.join(ex_dir, old))
    except Exception as e:
        logger.warning(f"[数据库] 清理压缩备份失败：{type(e).__name__}: {e}")


def _daily_zip(day, src):
    """每日冷备：把当天快照压成 zip 放到 data/backups/（用 .bak 而不是正在写的库）"""
    out = os.path.join(_backup_dir(), f"daily_{day}.zip")
    if os.path.exists(out) or not os.path.exists(src):
        return out
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(src, arcname=os.path.basename(_db_path))
        _prune_zips(30)
        return out
    except Exception as e:
        logger.warning(f"[数据库] 每日压缩备份失败：{type(e).__name__}: {e}")
        return ""


def _periodic_snapshots():
    """每日 / 每周 / 每月 分层快照 + 每日 zip"""
    lt = time.localtime()
    day = time.strftime("%Y%m%d", lt)
    base = _db_path
    daily = f"{base}.daily_{day}.bak"
    if not os.path.exists(daily):
        _snapshot(daily, "每日")
        _prune_named(r"\.daily_\d{8}\.bak$", keep=30)
    _daily_zip(day, daily)
    if lt.tm_wday == 0:
        weekly = f"{base}.weekly_{day}.bak"
        if not os.path.exists(weekly):
            _snapshot(weekly, "每周")
            _prune_named(r"\.weekly_\d{8}\.bak$", keep=12)
    month = time.strftime("%Y%m", lt)
    monthly = f"{base}.monthly_{month}.bak"
    if not os.path.exists(monthly):
        _snapshot(monthly, "每月")
        _prune_named(r"\.monthly_\d{6}\.bak$", keep=12)


def maybe_backup(min_gap=3600):
    """每小时整库备份；按小时/每日/每周/每月分层保留"""
    global _last_backup
    now = time.time()
    if not _db_path or now - _last_backup < min_gap or not os.path.exists(_db_path):
        return
    _last_backup = now
    try:
        with _lock:
            # 落后保护：新库用户数如果比旧 .bak 少太多，先保住旧备份再覆盖
            old = _db_path + ".bak"
            if os.path.exists(old):
                old_n = _user_count(old)
                new_n = len(_conn.execute("SELECT 1 FROM users").fetchall())
                if old_n >= 10 and new_n < old_n * 0.6:
                    guard = f"{old}.guard_{time.strftime('%Y%m%d_%H%M%S')}"
                    if not os.path.exists(guard):
                        os.replace(old, guard)
                    logger.warning(
                        f"[数据库] 用户数从 {old_n} 掉到 {new_n}，旧备份已另存为 {os.path.basename(guard)}")
        # 最近一份（每小时）
        _snapshot(_db_path + ".bak", "最近")
        # 每小时一份（保留 7 天）
        hour_stamp = time.strftime("%Y%m%d_%H")
        hourly = f"{_db_path}.{hour_stamp}.bak"
        if not os.path.exists(hourly):
            _snapshot(hourly, "每小时")
            _prune_hourly_backups(168)
        # 每天 / 每周 / 每月
        _periodic_snapshots()
    except Exception as e:
        logger.warning(f"[数据库] 备份失败：{type(e).__name__}: {e}")


def _write(fn):
    """在一个事务里执行 fn(cursor)，出错回滚"""
    with _lock:
        cur = _conn.cursor()
        cur.execute("BEGIN")
        try:
            fn(cur)
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise


# ============ 用户档 / 群配置（JSON 列） ============
def delete_group_users(group_key):
    """显式删除某个群的全部用户行（「清除用户数据」专用，绕开缩水保护）"""
    with _lock:
        _conn.execute("DELETE FROM users WHERE group_key=?", (str(group_key),))
    maybe_backup()


def clear_all():
    """显式清空所有用户与群配置（「清空全部数据」专用）"""
    with _lock:
        _conn.execute("DELETE FROM users")
        _conn.execute("DELETE FROM groups")
    maybe_backup()


def load_users():
    out = {}
    with _lock:
        rows = _conn.execute("SELECT group_key, user_key, data FROM users").fetchall()
    for g, u, d in rows:
        try:
            out.setdefault(str(g), {})[str(u)] = json.loads(d)
        except (json.JSONDecodeError, TypeError):
            logger.info(f"[数据库] 用户 {g}/{u} 存档损坏，已跳过")
    return out


def save_users(data):
    """整表落盘：UPSERT 为主，只有在内存里确实是「删掉了用户」时才删库里的行。

    以前是 DELETE + 全量 INSERT，任何进程内存里只有少量用户就会把整库清空。
    """
    now = _now()
    rows = []
    for g, users in data.items():
        if not isinstance(users, dict):
            continue
        for u, d in users.items():
            rows.append((str(g), str(u), json.dumps(d, ensure_ascii=False), now))

    def _run(cur):
        cur.executemany(
            "INSERT INTO users(group_key, user_key, data, updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(group_key, user_key) DO UPDATE SET "
            "data=excluded.data, updated_at=excluded.updated_at",
            rows,
        )
        db_keys = {(str(g), str(u)) for g, u in
                   cur.execute("SELECT group_key, user_key FROM users").fetchall()}
        mem_keys = {(r[0], r[1]) for r in rows}
        missing = db_keys - mem_keys
        if not missing:
            return
        # 内存行数远少于库里 → 多半是「只加载了一部分」的进程在写，跳过删除保命
        if len(mem_keys) >= max(10, int(len(db_keys) * 0.8)):
            cur.executemany(
                "DELETE FROM users WHERE group_key=? AND user_key=?", list(missing))
        else:
            logger.warning(
                f"[数据库] 内存里只有 {len(mem_keys)} 个用户、库里 {len(db_keys)} 个，"
                f"跳过删除 {len(missing)} 行（疑似不完整加载）")

    _write(_run)
    maybe_backup()


def load_groups():
    out = {}
    with _lock:
        rows = _conn.execute("SELECT group_key, data FROM groups").fetchall()
    for g, d in rows:
        try:
            out[str(g)] = json.loads(d)
        except (json.JSONDecodeError, TypeError):
            logger.info(f"[数据库] 群 {g} 配置损坏，已跳过")
    return out


def save_groups(data):
    now = _now()
    rows = [(str(g), json.dumps(cfg, ensure_ascii=False), now)
            for g, cfg in data.items()]

    def _run(cur):
        cur.executemany(
            "INSERT INTO groups(group_key, data, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(group_key) DO UPDATE SET "
            "data=excluded.data, updated_at=excluded.updated_at",
            rows,
        )
        db_keys = {str(g) for (g,) in
                   cur.execute("SELECT group_key FROM groups").fetchall()}
        mem_keys = {r[0] for r in rows}
        missing = db_keys - mem_keys
        if missing and len(mem_keys) >= max(5, int(len(db_keys) * 0.5)):
            cur.executemany("DELETE FROM groups WHERE group_key=?", [(g,) for g in missing])

    _write(_run)
    maybe_backup()


# ============ 漂流瓶（列式表） ============
def load_bottles():
    with _lock:
        rows = _conn.execute(
            "SELECT sender, content, time FROM bottles ORDER BY id").fetchall()
    return [{"sender": s, "content": c, "time": int(t)} for s, c, t in rows]


def save_bottles(items):
    rows = [(str(i.get("sender", "")), str(i.get("content", "")),
             int(i.get("time", 0) or 0)) for i in items]

    def _run(cur):
        cur.execute("DELETE FROM bottles")
        cur.executemany(
            "INSERT INTO bottles(sender, content, time) VALUES(?,?,?)", rows)

    _write(_run)


# ============ 管理日志（列式表） ============
def load_ops():
    out = {}
    with _lock:
        rows = _conn.execute(
            "SELECT group_key, time, actor, action, target, detail "
            "FROM ops_log ORDER BY id").fetchall()
    for g, t, actor, action, target, detail in rows:
        out.setdefault(str(g), []).append({
            "时间": t, "操作人": actor, "操作": action,
            "对象": target, "详情": detail,
        })
    return out


def save_ops(data, keep=200):
    rows = []
    for g, lst in data.items():
        if not isinstance(lst, list):
            continue
        for it in lst[-keep:]:
            rows.append((
                str(g), str(it.get("时间", "")), str(it.get("操作人", "")),
                str(it.get("操作", "")), str(it.get("对象", "")),
                str(it.get("详情", "")),
            ))

    def _run(cur):
        cur.execute("DELETE FROM ops_log")
        cur.executemany(
            "INSERT INTO ops_log(group_key, time, actor, action, target, detail) "
            "VALUES(?,?,?,?,?,?)", rows)

    _write(_run)


# ============ 寄售市场（列式表） ============
# 核心字段走列，其余字段（装备突破/洗练、灵宠数据、上架时间）整体存 extra(JSON)，
# 避免重启后「突破/洗练/灵宠」丢失、上架时间被重置导致 7 天不过期。
_MARKET_COLS = ("id", "群", "卖家", "卖家昵称", "名称", "类型", "品质",
                "强化", "价格", "银行回收", "时间")


def _stamp_text(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return time.strftime("%Y-%m-%d %H:%M:%S")


def _parse_stamp(text):
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError, OverflowError):
        return 0.0


def load_market():
    with _lock:
        rows = _conn.execute(
            "SELECT id, group_key, seller, seller_nick, name, type, quality, "
            "plus, price, bank_recycle, created_at, extra FROM market ORDER BY id"
        ).fetchall()
    out = []
    for r in rows:
        item = {
            "id": r[0], "群": str(r[1]), "卖家": r[2], "卖家昵称": r[3],
            "名称": r[4], "类型": r[5], "品质": r[6], "强化": int(r[7] or 0),
            "价格": int(r[8] or 0), "银行回收": bool(r[9]),
        }
        if r[11]:
            try:
                extra = json.loads(r[11])
                if isinstance(extra, dict):
                    item.update(extra)
            except (ValueError, TypeError):
                pass
        ts = _parse_stamp(r[10])
        if ts:
            item["时间"] = ts
        out.append(item)
    return out


def save_market(items):
    rows = []
    for it in items:
        extra = {k: v for k, v in it.items() if k not in _MARKET_COLS}
        rows.append((
            int(it.get("id") or 0), str(it.get("群", "")), str(it.get("卖家", "")),
            str(it.get("卖家昵称", "")), str(it.get("名称", "")),
            str(it.get("类型", "")), str(it.get("品质", "")),
            int(it.get("强化", 0) or 0), int(it.get("价格", 0) or 0),
            1 if it.get("银行回收") else 0,
            _stamp_text(it.get("时间")),
            json.dumps(extra, ensure_ascii=False),
        ))

    def _run(cur):
        cur.execute("DELETE FROM market")
        cur.executemany(
            "INSERT INTO market(id, group_key, seller, seller_nick, name, type, "
            "quality, plus, price, bank_recycle, created_at, extra) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    _write(_run)


# ============ 统计（给 zhuan.py 校验用） ============
def stats():
    with _lock:
        out = {}
        for table in ("users", "groups", "bottles", "ops_log", "market"):
            out[table] = _conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return out


# ============ 从一个 JSON 目录导入（首次启动 / zhuan.py 共用） ============
def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
        logger.warning(f"[迁移] 读取 {path} 失败：{type(e).__name__}: {e}")
        return default


def import_json(data_dir):
    """把 data_dir 下的老 JSON 存档写进当前库，返回各类数量统计"""
    result = {}
    users = _read_json(os.path.join(data_dir, "user_data.json"), {})
    groups = _read_json(os.path.join(data_dir, "group_data.json"), {})
    bottles = _read_json(os.path.join(data_dir, "bottle.json"), [])
    ops = _read_json(os.path.join(data_dir, "ops_log.json"), {})
    market = _read_json(os.path.join(data_dir, "market.json"), [])

    if isinstance(users, dict):
        save_users(users)
        result["users"] = sum(len(v) for v in users.values() if isinstance(v, dict))
    if isinstance(groups, dict):
        save_groups(groups)
        result["groups"] = len(groups)
    if isinstance(bottles, list):
        save_bottles(bottles)
        result["bottles"] = len(bottles)
    if isinstance(ops, dict):
        save_ops(ops)
        result["ops_log"] = sum(len(v) for v in ops.values() if isinstance(v, list))
    if isinstance(market, list):
        save_market(market)
        result["market"] = len(market)
    set_meta("imported_at", _now())
    return result
