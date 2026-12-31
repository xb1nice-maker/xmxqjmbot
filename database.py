import random
import json
import logging
from datetime import datetime
import psycopg2
from psycopg2 import pool
from psycopg2.extras import RealDictCursor
from config import DATABASE_URL

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

EMOJI_POOL = [
    "🔥", "🚀", "🎁", "⭐", "🎉", "💎", "🍿", "🍔", "🍕", "🍰",
    "🍦", "🍩", "⚽️", "🏀", "🎮", "🎯", "🎲", "🎨", "🎭", "🎪",
    "🎫", "👑", "🏆", "🥇", "🐱", "🐶", "🐼", "🦊", "🐯"
]

try:
    db_pool = pool.ThreadedConnectionPool(1, 20, DATABASE_URL)
    logger.info("✅ 数据库连接池初始化成功！")
except Exception as e:
    logger.error(f"❌ 数据库连接池初始化失败: {e}")
    db_pool = None

def get_connection():
    if db_pool:
        return db_pool.getconn()
    return psycopg2.connect(DATABASE_URL)

def release_connection(conn):
    if db_pool and conn:
        db_pool.putconn(conn)
    elif conn:
        conn.close()

def generate_emoji_code(length=7):
    return "".join(random.choices(EMOJI_POOL, k=length))

def init_db():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id BIGINT PRIMARY KEY,
                    role VARCHAR(20) DEFAULT 'user',
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS file_bundles (
                    code VARCHAR(50) PRIMARY KEY,
                    user_id BIGINT,
                    file_id TEXT,
                    files TEXT,
                    file_count INT DEFAULT 1,
                    protect_content BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );
            """)

            cur.execute("""
                ALTER TABLE file_bundles 
                ADD COLUMN IF NOT EXISTS protect_content BOOLEAN DEFAULT FALSE;
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS user_extractions (
                    user_id BIGINT,
                    code VARCHAR(50),
                    last_extracted_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, code)
                );
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS cloned_bots (
                    token VARCHAR(100) PRIMARY KEY,
                    admin_id BIGINT,
                    bot_username VARCHAR(100),
                    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
                );
            """)

            cur.execute("""
                CREATE TABLE IF NOT EXISTS system_settings (
                    key VARCHAR(50) PRIMARY KEY,
                    value TEXT
                );
            """)

            # 保存通过防失联群验证的用户；到期后重新向 Telegram 核实。
            cur.execute("""
                CREATE TABLE IF NOT EXISTS membership_verifications (
                    user_id BIGINT PRIMARY KEY,
                    verified_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMPTZ NOT NULL
                );
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_membership_verifications_expires_at
                ON membership_verifications(expires_at);
            """)

            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_file_bundles_user_id 
                ON file_bundles(user_id);
            """)
            
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_cloned_bots_admin_id 
                ON cloned_bots(admin_id);
            """)

            conn.commit()
            logger.info("✅ 数据库表结构与索引初始化完成！")
    except Exception as e:
        logger.error(f"❌ 数据库初始化失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def get_setting(key: str, default: str = "") -> str:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM system_settings WHERE key = %s;", (key,))
            row = cur.fetchone()
            return row[0] if row else default
    except Exception as e:
        logger.error(f"获取系统配置失败: {e}")
        return default
    finally:
        release_connection(conn)

def set_setting(key: str, value: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO system_settings (key, value) 
                VALUES (%s, %s) 
                ON CONFLICT (key) DO UPDATE SET value = %s;
            """, (key, value, value))
            conn.commit()
    except Exception as e:
        logger.error(f"保存系统配置失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def save_cloned_bot(token: str, admin_id: int, bot_username: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO cloned_bots (token, admin_id, bot_username)
                VALUES (%s, %s, %s)
                ON CONFLICT (token) DO UPDATE SET admin_id = %s, bot_username = %s;
            """, (token, int(admin_id), bot_username, int(admin_id), bot_username))
            conn.commit()
    except Exception as e:
        logger.error(f"保存克隆机器人失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def get_all_cloned_bots():
    conn = get_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT token, admin_id, bot_username FROM cloned_bots;")
            return cur.fetchall()
    except Exception as e:
        logger.error(f"获取所有克隆机器人失败: {e}")
        return []
    finally:
        release_connection(conn)

def delete_cloned_bot(token: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM cloned_bots WHERE token = %s;", (token,))
            conn.commit()
    except Exception as e:
        logger.error(f"删除克隆机器人失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def get_all_admins():
    """获取所有管理员用户列表"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, created_at FROM users WHERE role = 'admin' ORDER BY created_at DESC;")
            return cur.fetchall()
    except Exception as e:
        logger.error(f"获取管理员列表失败: {e}")
        return []
    finally:
        release_connection(conn)

def demote_admin(user_id: int):
    """将管理员降级为普通用户"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET role = 'user' WHERE user_id = %s;", (user_id,))
            conn.commit()
    except Exception as e:
        logger.error(f"降级管理员失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def check_user_code_cooldown(user_id: int, code: str, hours: int = 2):
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT 
                    last_extracted_at,
                    EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - last_extracted_at)) AS elapsed
                FROM user_extractions 
                WHERE user_id = %s AND code = %s;
            """, (user_id, code))
            row = cur.fetchone()
            
            if not row or not row[0]:
                return False, 0
            
            elapsed_seconds = row[1]
            cooldown_seconds = hours * 3600

            if elapsed_seconds < cooldown_seconds:
                remaining = int(cooldown_seconds - elapsed_seconds)
                return True, remaining
            return False, 0
    except Exception as e:
        logger.error(f"检查用户提取码 CD 失败: {e}")
        return False, 0
    finally:
        release_connection(conn)

def update_user_code_extraction(user_id: int, code: str):
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO user_extractions (user_id, code, last_extracted_at)
                VALUES (%s, %s, CURRENT_TIMESTAMP)
                ON CONFLICT (user_id, code) 
                DO UPDATE SET last_extracted_at = CURRENT_TIMESTAMP;
            """, (user_id, code))
            conn.commit()
    except Exception as e:
        logger.error(f"更新用户提取时间失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def is_membership_verified(user_id: int) -> bool:
    """检查用户是否有尚未过期的防失联群验证记录。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM membership_verifications WHERE user_id = %s AND expires_at > CURRENT_TIMESTAMP;",
                (int(user_id),)
            )
            return cur.fetchone() is not None
    except Exception as e:
        logger.error("读取群验证记录失败 [User: %s]: %s", user_id, e)
        return False
    finally:
        release_connection(conn)

def save_membership_verification(user_id: int, days: int = 7):
    """保存成功的群验证，默认有效 7 天。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO membership_verifications (user_id, verified_at, expires_at)
                VALUES (%s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP + (%s * INTERVAL '1 day'))
                ON CONFLICT (user_id) DO UPDATE SET
                    verified_at = CURRENT_TIMESTAMP,
                    expires_at = CURRENT_TIMESTAMP + (%s * INTERVAL '1 day');
            """, (int(user_id), int(days), int(days)))
            conn.commit()
    except Exception as e:
        logger.error("保存群验证记录失败 [User: %s]: %s", user_id, e)
        conn.rollback()
    finally:
        release_connection(conn)

def add_user_if_not_exists(user_id: int):
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO users (user_id) 
                VALUES (%s) 
                ON CONFLICT (user_id) DO NOTHING;
            """, (user_id,))
            conn.commit()
    except Exception as e:
        logger.error(f"添加用户失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def is_banned(user_id: int) -> bool:
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("SELECT role FROM users WHERE user_id = %s;", (user_id,))
            row = cur.fetchone()
            return True if row and row[0] == 'blacklist' else False
    except Exception as e:
        logger.error(f"检查黑名单状态失败: {e}")
        return False
    finally:
        release_connection(conn)

def get_user_role_from_db(user_id: int) -> str:
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("SELECT role FROM users WHERE user_id = %s;", (user_id,))
            row = cur.fetchone()
            return row[0] if row and row[0] else "user"
    except Exception as e:
        logger.error(f"获取用户角色失败: {e}")
        return "user"
    finally:
        release_connection(conn)

def ban_user(user_id: int):
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO users (user_id, role) 
                VALUES (%s, 'blacklist') 
                ON CONFLICT (user_id) DO UPDATE SET role = 'blacklist';
            """, (user_id,))
            conn.commit()
    except Exception as e:
        logger.error(f"拉黑用户失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def unban_user(user_id: int):
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("UPDATE users SET role = 'user' WHERE user_id = %s;", (user_id,))
            conn.commit()
    except Exception as e:
        logger.error(f"解封用户失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def get_all_user_ids():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id FROM users;")
            rows = cur.fetchall()
            return [r[0] for r in rows]
    except Exception as e:
        logger.error(f"获取所有用户ID失败: {e}")
        return []
    finally:
        release_connection(conn)

def set_user_role(user_id: int, role: str):
    conn = get_connection()
    try:
        user_id = int(user_id)
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO users (user_id, role) 
                VALUES (%s, %s) 
                ON CONFLICT (user_id) DO UPDATE SET role = %s;
            """, (user_id, role, role))
            conn.commit()
    except Exception as e:
        logger.error(f"❌ 设置用户角色失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def save_user_pack(user_id: int, files: list, protect_content: bool = False) -> str:
    # 数据表已在程序启动时初始化；生成提取码时不重复执行 DDL。
    conn = get_connection()
    try:
        clean_user_id = int(user_id)
        files_json = json.dumps(files, ensure_ascii=False)
        first_msg_id = str(files[0]["msg_id"]) if files and "msg_id" in files[0] else "0"

        for _ in range(10):
            code = generate_emoji_code()
            try:
                with conn.cursor() as cur:
                    cur.execute("""
                        INSERT INTO file_bundles (code, user_id, file_id, files, file_count, protect_content)
                        VALUES (%s, %s, %s, %s, %s, %s);
                    """, (code, clean_user_id, first_msg_id, files_json, len(files), protect_content))
                    conn.commit()
                    return code
            except psycopg2.IntegrityError:
                conn.rollback()
                continue
                
        raise RuntimeError("无法生成唯一的提取码")
    except Exception as e:
        logger.error(f"❌ 写入 file_bundles 数据库失败: {e}")
        conn.rollback()
        raise e
    finally:
        release_connection(conn)

def update_pack_protect_status(code: str, protect_status: bool):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE file_bundles 
                SET protect_content = %s 
                WHERE code = %s;
            """, (protect_status, code))
            conn.commit()
    except Exception as e:
        logger.error(f"❌ 更新提取码保护状态失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)



def get_user_packs_page(user_id: int, page: int = 1, per_page: int = 5):
    """只读取用户当前页的提取码，避免每次翻页扫描并解析全部历史文件包。"""
    conn = get_connection()
    try:
        page = max(1, int(page)); per_page = max(1, min(int(per_page), 50))
        offset = (page - 1) * per_page
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT COUNT(*) AS total FROM file_bundles WHERE user_id = %s;", (int(user_id),))
            total = int(cur.fetchone()["total"])
            cur.execute("""
                SELECT code, files, file_id, file_count, protect_content
                FROM file_bundles WHERE user_id = %s
                ORDER BY created_at DESC LIMIT %s OFFSET %s;
            """, (int(user_id), per_page, offset))
            rows = cur.fetchall()
            result = []
            for row in rows:
                raw = row.get("files")
                if raw:
                    try: count = len(json.loads(raw) if isinstance(raw, str) else raw)
                    except Exception: count = row.get("file_count") or 0
                else:
                    count = row.get("file_count") or (1 if row.get("file_id") else 0)
                result.append({"code": row["code"], "count": int(count), "protect_content": row.get("protect_content", False)})
            return {"items": result, "total": total}
    except Exception as e:
        logger.error("分页读取用户提取码失败: %s", e)
        return {"items": [], "total": 0}
    finally:
        release_connection(conn)


def get_all_global_packs_page(page: int = 1, per_page: int = 5):
    """只读取全局文件码库当前页，避免全表读取造成管理页面卡顿。"""
    conn = get_connection()
    try:
        page = max(1, int(page)); per_page = max(1, min(int(per_page), 50))
        offset = (page - 1) * per_page
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT COUNT(*) AS total FROM file_bundles;")
            total = int(cur.fetchone()["total"])
            cur.execute("""
                SELECT code, user_id, files, file_id, file_count, protect_content
                FROM file_bundles ORDER BY created_at DESC LIMIT %s OFFSET %s;
            """, (per_page, offset))
            rows = cur.fetchall()
            result = []
            for row in rows:
                raw = row.get("files")
                if raw:
                    try: count = len(json.loads(raw) if isinstance(raw, str) else raw)
                    except Exception: count = row.get("file_count") or 0
                else:
                    count = row.get("file_count") or (1 if row.get("file_id") else 0)
                result.append({"code": row["code"], "owner_id": row["user_id"], "count": int(count), "protect_content": row.get("protect_content", False)})
            return {"items": result, "total": total}
    except Exception as e:
        logger.error("分页读取全局提取码失败: %s", e)
        return {"items": [], "total": 0}
    finally:
        release_connection(conn)


def delete_user_pack(user_id: int, code: str) -> bool:
    """仅允许删除本人名下的文件码。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM file_bundles WHERE code = %s AND user_id = %s RETURNING code;", (code, int(user_id)))
            deleted = cur.fetchone() is not None
            if deleted:
                cur.execute("DELETE FROM user_extractions WHERE code = %s;", (code,))
                conn.commit()
            else:
                conn.rollback()
            return deleted
    except Exception as e:
        logger.error("用户删除自己的提取码失败: %s", e)
        conn.rollback()
        return False
    finally:
        release_connection(conn)


def update_user_pack_protect_status(user_id: int, code: str, protect_status: bool) -> bool:
    """仅允许修改本人名下文件码的防转发设置。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE file_bundles SET protect_content = %s WHERE code = %s AND user_id = %s RETURNING code;", (bool(protect_status), code, int(user_id)))
            changed = cur.fetchone() is not None
            conn.commit()
            return changed
    except Exception as e:
        logger.error("用户修改防转发设置失败: %s", e)
        conn.rollback()
        return False
    finally:
        release_connection(conn)


def get_user_packs(user_id: int):
    conn = get_connection()
    try:
        clean_user_id = int(user_id)
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT code, files, file_id, created_at, protect_content
                FROM file_bundles 
                WHERE user_id = %s 
                ORDER BY created_at DESC;
            """, (clean_user_id,))
            rows = cur.fetchall()
            
            results = []
            for r in rows:
                files_data = []
                if r.get("files"):
                    files_data = json.loads(r["files"]) if isinstance(r["files"], str) else r["files"]
                elif r.get("file_id"):
                    files_data = [{"file_id": r["file_id"], "type": "document"}]
                    
                results.append({
                    "code": r["code"],
                    "count": len(files_data),
                    "protect_content": r.get("protect_content", False)
                })
            return results
    except Exception as e:
        logger.error(f"❌ 获取用户提取码列表失败: {e}")
        return []
    finally:
        release_connection(conn)

def get_pack_by_code(code: str):
    conn = get_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM file_bundles WHERE code = %s;", (code,))
            row = cur.fetchone()
            if not row:
                return None
            
            files_data = []
            if row.get("files"):
                files_data = json.loads(row["files"]) if isinstance(row["files"], str) else row["files"]
            elif row.get("file_id"):
                files_data = [{"file_id": row["file_id"], "type": "document"}]

            return {
                "code": row["code"],
                "owner_id": row.get("user_id"),
                "count": len(files_data),
                "files": files_data,
                "protect_content": row.get("protect_content", False)
            }
    except Exception as e:
        logger.error(f"读取提取码失败: {e}")
        return None
    finally:
        release_connection(conn)

def get_all_global_packs():
    conn = get_connection()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""
                SELECT code, user_id, files, file_id, protect_content 
                FROM file_bundles 
                ORDER BY created_at DESC;
            """)
            rows = cur.fetchall()
            
            results = []
            for r in rows:
                files_data = []
                if r.get("files"):
                    files_data = json.loads(r["files"]) if isinstance(r["files"], str) else r["files"]
                elif r.get("file_id"):
                    files_data = [{"file_id": r["file_id"], "type": "document"}]
                    
                results.append({
                    "code": r["code"],
                    "owner_id": r["user_id"],
                    "count": len(files_data),
                    "protect_content": r.get("protect_content", False)
                })
            return results
    except Exception as e:
        logger.error(f"获取全局提取码失败: {e}")
        return []
    finally:
        release_connection(conn)

def delete_pack_by_code(code: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM file_bundles WHERE code = %s;", (code,))
            cur.execute("DELETE FROM user_extractions WHERE code = %s;", (code,))
            conn.commit()
    except Exception as e:
        logger.error(f"删除提取码失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

def clear_all_file_bundles() -> bool:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM file_bundles;")
            cur.execute("DELETE FROM user_extractions;")
            conn.commit()
            return True
    except Exception as e:
        logger.error(f"一键清空数据库失败: {e}")
        conn.rollback()
        return False
    finally:
        release_connection(conn)

def get_system_stats():
    conn = get_connection()
    stats = {"total_users": 0, "total_packs": 0, "total_banned": 0}
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT 
                    (SELECT COUNT(*) FROM users) AS total_users,
                    (SELECT COUNT(*) FROM file_bundles) AS total_packs,
                    (SELECT COUNT(*) FROM users WHERE role = 'blacklist') AS total_banned;
            """)
            row = cur.fetchone()
            if row:
                stats["total_users"], stats["total_packs"], stats["total_banned"] = row
    except Exception as e:
        logger.error(f"获取系统统计失败: {e}")
    finally:
        release_connection(conn)
    return stats