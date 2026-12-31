from config import ADMIN_ID
from database import get_user_role_from_db

ROLE_SUPER_ADMIN = "super_admin"
ROLE_ADMIN = "admin"
ROLE_USER = "user"
ROLE_BLACKLIST = "blacklist"

def get_user_role(user_id: int) -> str:
    """一次数据库查询取得角色（黑名单本身就是 users.role），减少每次消息的 DB 往返。"""
    if int(user_id) == int(ADMIN_ID):
        return ROLE_SUPER_ADMIN
    role = get_user_role_from_db(int(user_id))
    if not role:
        return ROLE_USER
    role = str(role).lower()
    return role if role in {ROLE_ADMIN, ROLE_SUPER_ADMIN, ROLE_USER, ROLE_BLACKLIST} else ROLE_USER
