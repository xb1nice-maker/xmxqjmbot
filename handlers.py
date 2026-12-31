import math
import time
import random
import asyncio
import logging
from telegram import (
    Update, ReplyKeyboardMarkup, KeyboardButton, 
    InlineKeyboardButton, InlineKeyboardMarkup,
    InputMediaDocument, InputMediaPhoto, InputMediaVideo, InputMediaAudio, Bot
)
from telegram.ext import ContextTypes
from permissions import get_user_role, ROLE_SUPER_ADMIN, ROLE_ADMIN, ROLE_BLACKLIST
from config import REQUIRED_GROUP_ID, ADMIN_ID
import database as db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

SUPER_ADMIN_ID = 8762272568

# 成功验证后保存 7 天；同时使用进程内缓存，避免每次操作都查询数据库。
_MEMBERSHIP_CACHE_TTL = 7 * 24 * 60 * 60.0
_membership_cache = {}

def is_admin_user(user_id: int, role: str) -> bool:
    return (user_id == SUPER_ADMIN_ID) or (user_id == ADMIN_ID) or (role in [ROLE_SUPER_ADMIN, ROLE_ADMIN])

async def check_user_membership(
    update: Update, context: ContextTypes.DEFAULT_TYPE, role: str = None
) -> bool:
    """保留防失联群验证；仅短暂缓存成功结果，过期后重新核实。"""
    user = update.effective_user
    if not user:
        return False
    user_id = user.id
    if role is None:
        role = await asyncio.to_thread(get_user_role, user_id)
    if is_admin_user(user_id, role):
        return True

    now = time.monotonic()
    if _membership_cache.get(user_id, 0.0) > now:
        return True
    _membership_cache.pop(user_id, None)

    # 进程重启后从数据库恢复有效验证记录；有效期内不再请求 Telegram 群成员接口。
    has_saved_verification = await asyncio.to_thread(
        db.is_membership_verified, user_id
    )
    if has_saved_verification:
        _membership_cache[user_id] = now + _MEMBERSHIP_CACHE_TTL
        return True

    try:
        member = await context.bot.get_chat_member(
            chat_id=REQUIRED_GROUP_ID, user_id=user_id
        )
        if member.status in ("creator", "administrator", "member"):
            _membership_cache[user_id] = now + _MEMBERSHIP_CACHE_TTL
            await asyncio.to_thread(db.save_membership_verification, user_id, 7)
            return True
    except Exception as e:
        logger.error("防失联群成员验证失败 [User: %s]: %s", user_id, e)

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 联系客服/管理购买 VIP", url="https://t.me/ipq123")]
    ])
    msg_text = (
        "🚫 **访问受限！**\n\n"
        "检测到你尚未加入 **VIP 防失联群组**，禁止使用本机器人。\n\n"
        "⚠️ 本机器人仅限 VIP 会员使用，请联系客服/管理开通购买 VIP 权限后再试！"
    )
    try:
        if update.callback_query:
            await update.callback_query.message.reply_text(
                msg_text, reply_markup=keyboard, parse_mode="Markdown"
            )
        elif update.message:
            await update.message.reply_text(
                msg_text, reply_markup=keyboard, parse_mode="Markdown"
            )
    except Exception as e:
        logger.error("发送未加群拦截消息失败: %s", e)
    return False

def get_main_keyboard(user_role: str, user_id: int = 0):
    # 普通用户只保留查询自己的文件码和赞助入口；上传/打包入口仅管理员可见。
    if is_admin_user(user_id, user_role):
        keyboard = [
            [KeyboardButton("📦 多文件打包模式"), KeyboardButton("🔍 我上传的文件码")],
            [KeyboardButton("☕️ 赞助机器人"), KeyboardButton("⚙️ 管理员功能")]
        ]
    else:
        keyboard = [
            [KeyboardButton("🔍 我上传的文件码")],
            [KeyboardButton("☕️ 赞助机器人")]
        ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

def get_packing_keyboard(protect_status: bool = False):
    protect_icon = "🔒 开启" if protect_status else "🔓 关闭"
    keyboard = [
        [KeyboardButton(f"🛡️ 防转发保护: {protect_icon}")],
        [KeyboardButton("✅ 完成打包并生成提取码"), KeyboardButton("❌ 取消打包")]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

def get_admin_keyboard():
    keyboard = [
        [KeyboardButton("📊 系统统计数据"), KeyboardButton("🗄️ 全局文件码库")],
        [KeyboardButton("📢 广播消息"), KeyboardButton("🚫 拉黑用户"), KeyboardButton("✅ 解封用户")],
        [KeyboardButton("➕ 添加管理员"), KeyboardButton("📋 管理员名单与删除")],
        [KeyboardButton("🤖 克隆机器人管理"), KeyboardButton("⚙️ 修改赞助链接")],
        [KeyboardButton("🗑️ 一键清空所有码"), KeyboardButton("↩️ 返回主菜单")]
    ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return

    user = update.effective_user
    if not user:
        return
    user_id = user.id
    role = await asyncio.to_thread(get_user_role, user_id)

    if role == ROLE_BLACKLIST:
        await update.message.reply_text("🚫 你已被列入黑名单，无法使用机器人。")
        return

    if not await check_user_membership(update, context, role):
        return

    context.user_data["packing_mode"] = False
    context.user_data["pack_files"] = []
    context.user_data["pack_protect"] = False  
    context.user_data["packing_progress_msg_id"] = None
    await asyncio.to_thread(db.add_user_if_not_exists, user_id)
    context.user_data["_db_user_registered"] = True

    welcome_text = (
        "👋 **欢迎使用小马星球专属解码机器人！**\n"
        "⚠️ **非会员用户禁止使用，联系管理 @ipq123 购买**\n\n"
        "-----------------------------------\n"
        "📜 **使用规则与注意事项：**\n"
        "1. 严禁上传/传输 **血腥、暴力、政治敏感** 等违规视频或文件！\n"
        "2. 一经发现违规使用，将**永久封禁账号**并清空全部文件！\n"
        "-----------------------------------\n\n"
        "💡 **快捷操作说明：**\n"
        "• **普通用户**：输入 7 位表情提取码即可提取文件，也可查询自己的文件码。\n"
        "• **管理员**：可直接上传单文件，或使用多文件打包模式生成提取码。\n\n"
        "👇 请选择下方的功能按钮，或直接发送 7 位表情提取码取件："
    )

    await update.message.reply_text(
        welcome_text,
        reply_markup=get_main_keyboard(role, user_id),
        parse_mode="Markdown"
    )

async def cmd_add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return
        
    user_id = update.effective_user.id
    current_role = await asyncio.to_thread(get_user_role, user_id)
    
    if not is_admin_user(user_id, current_role):
        await update.message.reply_text("❌ 您没有权限执行此操作。")
        return
        
    if not context.args:
        await update.message.reply_text("⚠️ 请指定要添加为管理员的用户 ID。\n用法：`/addadmin 目标用户ID`", parse_mode="Markdown")
        return
        
    try:
        target_user_id = int(context.args[0])
        await asyncio.to_thread(db.set_user_role, target_user_id, 'admin')
        await update.message.reply_text(f"✅ 成功将用户 `{target_user_id}` 提升为**管理员**！", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ 用户 ID 格式不正确，必须是纯数字。")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return

    user = update.effective_user
    if not user:
        return
    user_id = user.id
    role = await asyncio.to_thread(get_user_role, user_id)

    if role == ROLE_BLACKLIST:
        await update.message.reply_text("🚫 你已被列入黑名单，无法使用机器人功能。")
        return

    if not await check_user_membership(update, context, role):
        return

    text = update.message.text.strip()
    if not context.user_data.get("_db_user_registered"):
        await asyncio.to_thread(db.add_user_if_not_exists, user_id)
        context.user_data["_db_user_registered"] = True

    state = context.user_data.get("admin_state")
    if state and not is_admin_user(user_id, role):
        context.user_data["admin_state"] = None
        state = None

    # 统一处理 Emoji 变体选择符和空白，避免按钮文字看起来相同但字符串不完全相同。
    normalized_text = text.replace("\ufe0f", "").strip()
    normalized_clone_menu = "🤖 克隆机器人管理".replace("\ufe0f", "")

    if normalized_text == normalized_clone_menu:
        logger.info(
            "收到克隆机器人管理菜单请求：user_id=%s, role=%s",
            user_id, role
        )

        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 您没有权限执行此操作。")
            return

        try:
            cloned_list = await asyncio.to_thread(db.get_all_cloned_bots)
            text_content = (
                "🤖 克隆机器人管理后台\n\n"
                f"当前已登记的 Bot 数量：{len(cloned_list)} 个\n\n"
            )

            keyboard = []
            for item in cloned_list:
                token = item["token"]
                username = item["bot_username"] or "未知"
                masked_token = token[:6] + "..." + token[-4:]
                text_content += f"• @{username} ({masked_token})\n"
                keyboard.append([
                    InlineKeyboardButton(
                        f"🗑️ 删除克隆 @{username}",
                        callback_data=f"clone_del_{token}"
                    )
                ])

            keyboard.append([
                InlineKeyboardButton(
                    "➕ 添加新克隆 Bot",
                    callback_data="clone_add_start"
                )
            ])

            await update.message.reply_text(
                text_content,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception:
            logger.exception(
                "克隆机器人管理页面加载失败：user_id=%s",
                user_id
            )
            await update.message.reply_text(
                "⚠️ 克隆管理页面加载失败，请检查 Render 日志中的详细错误。"
            )
        return

    if state == "awaiting_clone_token":
        context.user_data["admin_state"] = None
        new_token = text
        
        temp_bot = Bot(token=new_token)
        try:
            await temp_bot.initialize()
            bot_info = await temp_bot.get_me()
            bot_username = bot_info.username
        except Exception as e:
            await update.message.reply_text(f"❌ **Token 无效或无法连接 Telegram API**\n错误原因: `{e}`", parse_mode="Markdown")
            return
        finally:
            try:
                await temp_bot.shutdown()
            except Exception:
                pass

        await asyncio.to_thread(db.save_cloned_bot, new_token, user_id, bot_username)
        from bot import start_single_cloned_bot
        started = await start_single_cloned_bot(new_token)
        if not started:
            await update.message.reply_text("⚠️ Token 已保存，但克隆机器人启动失败。请检查 Render 日志后再处理。")
            return
        
        await update.message.reply_text(
            f"✅ **克隆机器人添加成功并已在后台启动！**\n\n"
            f"• 机器人用户名：@{bot_username}\n"
            "• Token：已安全保存（不在聊天中显示）\n\n"
            f"现在用户可以直接给 @{bot_username} 发送提取码或文件了！",
            parse_mode="Markdown"
        )
        return

    if text == "➕ 添加管理员":
        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 您没有权限执行此操作。")
            return
        context.user_data["admin_state"] = "awaiting_add_admin"
        await update.message.reply_text("➕ **添加管理员指引**\n\n请直接回复你想添加为管理员的**用户 ID**（纯数字）：", parse_mode="Markdown")
        return

    if state == "awaiting_add_admin":
        context.user_data["admin_state"] = None
        if text.isdigit():
            target_id = int(text)
            await asyncio.to_thread(db.set_user_role, target_id, 'admin')
            await update.message.reply_text(f"✅ 成功将用户 `{target_id}` 提升为**管理员**！", parse_mode="Markdown")
        else:
            await update.message.reply_text("⚠️ 输入无效，用户 ID 必须为纯数字。")
        return

    if text == "📋 管理员名单与删除":
        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 您没有权限执行此操作。")
            return
        
        admins = await asyncio.to_thread(db.get_all_admins)
        msg_text = f"📋 **当前系统管理员名单 (共 {len(admins)} 人)：**\n\n"
        keyboard = []
        
        for adm in admins:
            adm_id = adm["user_id"]
            created = str(adm["created_at"])[:19]
            msg_text += f"• 用户 ID: `{adm_id}`\n  └ 添加时间: `{created}`\n\n"
            if adm_id != SUPER_ADMIN_ID and adm_id != user_id:
                keyboard.append([InlineKeyboardButton(f"🗑️ 移除管理员 {adm_id}", callback_data=f"remove_admin_{adm_id}")])
                
        if not keyboard:
            msg_text += "*(暂无其他可移除的子管理员)*"
            
        await update.message.reply_text(msg_text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
        return

    if state == "awaiting_broadcast":
        context.user_data["admin_state"] = None
        await start_broadcast(update, context, text)
        return

    elif state == "awaiting_ban":
        context.user_data["admin_state"] = None
        if text.isdigit():
            target_id = int(text)
            await asyncio.to_thread(db.ban_user, target_id)
            await update.message.reply_text(f"🚫 用户 `{target_id}` 已成功加入黑名单！", parse_mode="Markdown")
        else:
            await update.message.reply_text("⚠️ 输入无效，用户 ID 必须为纯数字。")
        return

    elif state == "awaiting_unban":
        context.user_data["admin_state"] = None
        if text.isdigit():
            target_id = int(text)
            await asyncio.to_thread(db.unban_user, target_id)
            await update.message.reply_text(f"✅ 用户 `{target_id}` 已从黑名单移出！", parse_mode="Markdown")
        else:
            await update.message.reply_text("⚠️ 输入无效，用户 ID 必须为纯数字。")
        return

    elif state == "awaiting_sponsor_url":
        context.user_data["admin_state"] = None
        new_url = text
        await asyncio.to_thread(db.set_setting, "sponsor_url", new_url)
        await update.message.reply_text(f"✅ **赞助链接已成功修改为：**\n`{new_url}`", parse_mode="Markdown")
        return

    if text == "⚙️ 修改赞助链接":
        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 您没有权限执行此操作。")
            return
        context.user_data["admin_state"] = "awaiting_sponsor_url"
        current_url = await asyncio.to_thread(db.get_setting, "sponsor_url", "https://t.me/ipq123")
        await update.message.reply_text(
            f"⚙️️ **修改赞助链接引导**\n\n"
            f"当前赞助链接为：`{current_url}`\n\n"
            f"请直接回复发送你想要设置的**新网址/链接**：",
            parse_mode="Markdown"
        )
        return

    if text == "🗑️ 一键清空所有码":
        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 您没有权限执行此操作。")
            return
        
        confirm_keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("⚠️ 确认清空所有提取码", callback_data="confirm_clear_all"),
                InlineKeyboardButton("❌ 取消操作", callback_data="cancel_clear_all")
            ]
        ])
        await update.message.reply_text(
            "⚠️ **高危操作确认**\n\n你正在尝试**一键清空数据库中所有的提取码和文件记录**！\n此操作不可逆，确定要全部删除吗？",
            reply_markup=confirm_keyboard,
            parse_mode="Markdown"
        )
        return

    if text == "📦 多文件打包模式":
        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 多文件打包仅限管理员使用。")
            return
        context.user_data["packing_mode"] = True
        context.user_data["pack_files"] = []
        context.user_data["pack_protect"] = False
        context.user_data["packing_progress_msg_id"] = None
        await update.message.reply_text(
            f"📦 **已进入多文件打包模式！**\n\n"
            f"现在你可以批量发送文件/图片/视频。\n"
            f"我会在收到文件时实时提示更新进度！\n"
            f"你可以点击下方按钮切换该文件包的防转发保护状态。\n"
            f"全部发送完毕后，请点击：\n"
            f"👇 **【✅ 完成打包并生成提取码】**",
            reply_markup=get_packing_keyboard(False),
            parse_mode="Markdown"
        )
        return

    elif text.startswith("🛡️ 防转发保护:"):
        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 此功能仅限管理员使用。")
            return
        if not context.user_data.get("packing_mode"):
            await update.message.reply_text("⚠️ 当前未处于打包模式。")
            return
        current_protect = context.user_data.get("pack_protect", False)
        new_protect = not current_protect
        context.user_data["pack_protect"] = new_protect
        
        status_word = "开启 (开启后用户无法转发/保存文件)" if new_protect else "关闭 (允许自由转发)"
        await update.message.reply_text(
            f"🛡️ **防转发状态已切换为：** `{status_word}`",
            reply_markup=get_packing_keyboard(new_protect),
            parse_mode="Markdown"
        )
        return

    elif text == "✅ 完成打包并生成提取码":
        if not is_admin_user(user_id, role):
            await update.message.reply_text("❌ 多文件打包仅限管理员使用。")
            return
        if not context.user_data.get("packing_mode"):
            await update.message.reply_text("⚠️ 当前未处于打包模式。", reply_markup=get_main_keyboard(role, user_id))
            return

        files = context.user_data.get("pack_files", [])
        if not files:
            await update.message.reply_text("⚠️ 你还没有发送任何有效文件！请先发送正常文件后再尝试打包。")
            return

        protect_status = context.user_data.get("pack_protect", False)
        code = await asyncio.to_thread(db.save_user_pack, user_id, files, protect_content=protect_status)
        context.user_data["packing_mode"] = False
        context.user_data["pack_files"] = []
        context.user_data["pack_protect"] = False
        context.user_data["packing_progress_msg_id"] = None

        protect_label = "🔒 开启" if protect_status else "🔓 关闭"
        await update.message.reply_text(
            f"🎉 **全部件数已打包完成！**\n\n"
            f"• 成功打包：`{len(files)}` 个有效文件\n"
            f"• 防转发保护：`{protect_label}`\n"
            f"• 表情提取码：`{code}`\n\n"
            f"👉 发送提取码 `{code}` 即可随时提取全部打包文件！",
            reply_markup=get_main_keyboard(role, user_id),
            parse_mode="Markdown"
        )
        return

    elif text == "❌ 取消打包":
        if not is_admin_user(user_id, role):
            context.user_data["packing_mode"] = False
            context.user_data["pack_files"] = []
            await update.message.reply_text("❌ 你没有正在进行的管理员打包任务。")
            return
        context.user_data["packing_mode"] = False
        context.user_data["pack_files"] = []
        context.user_data["pack_protect"] = False
        context.user_data["packing_progress_msg_id"] = None
        await update.message.reply_text("❌ 已取消打包，临时缓存已清空。", reply_markup=get_main_keyboard(role, user_id))
        return

    elif text == "🔍 我上传的文件码":
        await render_my_files_page(update, context, user_id=user_id, page=1, is_new_message=True)
        return

    elif text == "☕️ 赞助机器人":
        sponsor_url = await asyncio.to_thread(db.get_setting, "sponsor_url", "https://t.me/ipq123")
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔗 点击前往赞助页面", url=sponsor_url)]
        ])
        await update.message.reply_text(
            "☕️ **感谢你的支持！**\n\n请点击下方按钮前往赞助页面：", 
            reply_markup=keyboard, 
            parse_mode="Markdown"
        )
        return

    elif text in ["⚙️ 管理员功能", "⚙ 管理员功能"]:
        if is_admin_user(user_id, role):
            await update.message.reply_text("⚙️ **已进入管理员后台面板**\n请选择你需要进行的操作：", reply_markup=get_admin_keyboard(), parse_mode="Markdown")
        else:
            await update.message.reply_text("⛔️ 权限不足，只有管理员才能访问。")
        return

    elif text == "↩️ 返回主菜单":
        await update.message.reply_text("已返回主菜单：", reply_markup=get_main_keyboard(role, user_id))
        return

    elif text in ["📊 系统统计数据", "👥 查看用户数量"] and is_admin_user(user_id, role):
        stats = await asyncio.to_thread(db.get_system_stats)
        await update.message.reply_text(
            f"📊 **系统数据统计**\n\n"
            f"• 历史注册用户数：`{stats['total_users']}` 人\n"
            f"• 全局文件码总数：`{stats['total_packs']}` 个\n"
            f"• 当前黑名单人数：`{stats['total_banned']}` 人",
            parse_mode="Markdown"
        )
        return

    elif text == "🗄️ 全局文件码库" and is_admin_user(user_id, role):
        await render_admin_global_packs_page(update, context, page=1, is_new_message=True)
        return

    elif text == "📢 广播消息" and is_admin_user(user_id, role):
        context.user_data["admin_state"] = "awaiting_broadcast"
        await update.message.reply_text("📢 请在下方直接回复你想**群发广播的内容**：")
        return

    elif text == "🚫 拉黑用户" and is_admin_user(user_id, role):
        context.user_data["admin_state"] = "awaiting_ban"
        await update.message.reply_text("🚫 请回复你要拉黑的 **Telegram 用户 ID**（数字）：")
        return

    elif text == "✅ 解封用户" and is_admin_user(user_id, role):
        context.user_data["admin_state"] = "awaiting_unban"
        await update.message.reply_text("✅ 请回复你要解封的 **Telegram 用户 ID**（数字）：")
        return

    else:
        pack = await asyncio.to_thread(db.get_pack_by_code, text)
        if pack:
            if not is_admin_user(user_id, role):
                is_cd, remaining_sec = await asyncio.to_thread(db.check_user_code_cooldown, user_id, text, hours=2)
                if is_cd:
                    mins = math.ceil(remaining_sec / 60)
                    await update.message.reply_text(
                        f"⏳ **提取码冷却中**\n\n"
                        f"该提取码 `{text}` 在 2 小时内已被提取过！\n"
                        f"为了规避 Telegram 频率限制，请等待 **{mins} 分钟** 后再试。",
                        parse_mode="Markdown"
                    )
                    return

            protect_label = "🔒 开启" if pack.get("protect_content") else "🔓 关闭"
            await update.message.reply_text(
                f"📦 **成功识别提取码**：`{text}`\n"
                f"📦 **包含文件**：`{pack['count']}` 个\n"
                f"🛡️ **防转发状态**：`{protect_label}`\n"
                f"🚀 正在为您推送资源，请稍候...", 
                parse_mode="Markdown"
            )
            await send_batch_files(update, context, code=text, page=1, user_id=user_id, screen_group=0)
        else:
            await update.message.reply_text(f"❓ 未找到提取码：`{text}`，请检查是否输入正确。")

async def handle_files(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != "private":
        return

    user = update.effective_user
    if not user:
        return
    user_id = user.id
    role = await asyncio.to_thread(get_user_role, user_id)

    if role == ROLE_BLACKLIST or not await check_user_membership(update, context, role):
        return

    if not is_admin_user(user_id, role):
        await update.message.reply_text("❌ 抱歉，本机器人**仅限管理员**上传文件包。\n\n普通用户只能通过输入提取码来下载文件哦！")
        return

    if not context.user_data.get("_db_user_registered"):
        await asyncio.to_thread(db.add_user_if_not_exists, user_id)
        context.user_data["_db_user_registered"] = True
    msg = update.message
    
    file_type = "document"
    file_id = None
    is_valid_file = True

    try:
        if msg.photo:
            file_type = "photo"
            file_id = msg.photo[-1].file_id
        elif msg.video:
            file_type = "video"
            file_id = msg.video.file_id
        elif msg.audio:
            file_type = "audio"
            file_id = msg.audio.file_id
        elif msg.voice:
            file_type = "voice"
            file_id = msg.voice.file_id
        elif msg.document:
            file_type = "document"
            file_id = msg.document.file_id
        else:
            is_valid_file = False
    except Exception as e:
        logger.warning(f"⚠️ 提取文件 ID 失败: {e}")
        is_valid_file = False

    if not is_valid_file or not file_id:
        await msg.reply_text("⚠️ **检测到问题/受限文件，已自动去除！**\n该文件将不会进入任何生成的提取码中。", parse_mode="Markdown")
        return

    file_item = {"type": file_type, "file_id": file_id}

    # 无论是主 Bot 还是克隆 Bot，这里都统一检查 packing_mode 状态
    if context.user_data.get("packing_mode"):
        if "pack_files" not in context.user_data:
            context.user_data["pack_files"] = []
            
        current_files = context.user_data["pack_files"]
        MAX_PACK_FILES = 1500
        if len(current_files) >= MAX_PACK_FILES:
            await msg.reply_text(f"⚠️ 已达到单次打包上限 ({MAX_PACK_FILES} 个)！请点击【✅ 完成打包】。")
            return

        current_files.append(file_item)
        current_count = len(current_files)

        progress_msg_id = context.user_data.get("packing_progress_msg_id")
        status_text = (
            f"⏳ **正在缓存接收中...**\n"
            f"📦 当前已成功缓存：`{current_count}` 个文件\n\n"
            f"💡 发送完毕后，请点击下方【✅ 完成打包并生成提取码】。"
        )

        try:
            if progress_msg_id:
                await context.bot.edit_message_text(chat_id=msg.chat_id, message_id=progress_msg_id, text=status_text, parse_mode="Markdown")
            else:
                sent_msg = await msg.reply_text(status_text, parse_mode="Markdown")
                context.user_data["packing_progress_msg_id"] = sent_msg.message_id
        except Exception:
            sent_msg = await msg.reply_text(status_text, parse_mode="Markdown")
            context.user_data["packing_progress_msg_id"] = sent_msg.message_id
    else:
        status_msg = await msg.reply_text("⏳ **正在处理并生成提取码...**", parse_mode="Markdown")
        try:
            code = await asyncio.to_thread(db.save_user_pack, user_id, [file_item], protect_content=False)
            await status_msg.edit_text(
                f"✅ **文件转存成功！**\n\n"
                f"🎉 你的表情提取码为：\n`{code}`\n\n"
                f"💡 **使用方法**：在此对话框发送上面那串表情，即可直接提取文件！",
                parse_mode="Markdown"
            )
        except Exception as e:
            logger.error(f"❌ 保存文件失败: {e}")
            await status_msg.edit_text("⚠️ **检测到问题文件已被自动去除！** 未能生成提取码。")

async def start_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE, broadcast_text: str):
    all_users = await asyncio.to_thread(db.get_all_user_ids)
    await update.message.reply_text(f"⏳ 开始向 `{len(all_users)}` 名用户推送广播...", parse_mode="Markdown")
    success, failed = 0, 0
    for uid in all_users:
        try:
            await context.bot.send_message(chat_id=uid, text=f"📢 **系统广播通知**\n\n{broadcast_text}", parse_mode="Markdown")
            success += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1
    await update.message.reply_text(f"✅ 广播完毕！成功: `{success}`, 失败: `{failed}`", parse_mode="Markdown")

async def render_my_files_page(update, context, user_id, page=1, is_new_message=False):
    per_page = 5
    requested_page = max(1, int(page))
    result = await asyncio.to_thread(db.get_user_packs_page, user_id, requested_page, per_page)
    total = result["total"]
    if total <= 0:
        text = "📂 你当前还没有上传过任何文件。"
        if is_new_message: await update.message.reply_text(text)
        else: await update.callback_query.edit_message_text(text)
        return

    total_pages = math.ceil(total / per_page)
    page = max(1, min(requested_page, total_pages))
    if page != requested_page:
        result = await asyncio.to_thread(db.get_user_packs_page, user_id, page, per_page)
    current_packs = result["items"]
    msg_text = f"📁 **我的文件码管理 (第 {page}/{total_pages} 页)**\n\n"
    inline_keyboard = []
    for item in current_packs:
        code, count = item["code"], item["count"]
        protect = item.get("protect_content", False)
        protect_label = "🔒 开启" if protect else "🔓 关闭"
        toggle_label = "🔓 关闭保护" if protect else "🔒 开启保护"
        msg_text += f"• 表情码：`{code}` | 包含 {count} 个 | 防转发: `{protect_label}`\n"
        inline_keyboard.append([
            InlineKeyboardButton("📥 提取", callback_data=f"get_{code}"),
            InlineKeyboardButton(toggle_label, callback_data=f"toggle_{code}_{page}"),
            InlineKeyboardButton("🗑️ 删除", callback_data=f"del_{code}_{page}")
        ])
    nav_row = []
    if page > 1: nav_row.append(InlineKeyboardButton("⬅️ 上一页", callback_data=f"page_{page-1}"))
    if page < total_pages: nav_row.append(InlineKeyboardButton("下一页 ➡️", callback_data=f"page_{page+1}"))
    if nav_row: inline_keyboard.append(nav_row)
    markup = InlineKeyboardMarkup(inline_keyboard)
    if is_new_message: await update.message.reply_text(msg_text, reply_markup=markup, parse_mode="Markdown")
    else: await update.callback_query.edit_message_text(msg_text, reply_markup=markup, parse_mode="Markdown")


async def render_admin_global_packs_page(update, context, page=1, is_new_message=False):
    per_page = 5
    requested_page = max(1, int(page))
    result = await asyncio.to_thread(db.get_all_global_packs_page, requested_page, per_page)
    total = result["total"]
    if total <= 0:
        text = "🗄️ 全局文件码库为空。"
        if is_new_message: await update.message.reply_text(text)
        else: await update.callback_query.edit_message_text(text)
        return
    total_pages = math.ceil(total / per_page)
    page = max(1, min(requested_page, total_pages))
    if page != requested_page:
        result = await asyncio.to_thread(db.get_all_global_packs_page, page, per_page)
    current_packs = result["items"]
    msg_text = f"👑 **管理员专属 - 全局文件码数据库 (第 {page}/{total_pages} 页)**\n📊 系统的文件码总数：`{total}` 个\n\n"
    inline_keyboard = []
    for item in current_packs:
        owner, code, count = item["owner_id"], item["code"], item["count"]
        protect = item.get("protect_content", False)
        protect_label = "🔒 开启" if protect else "🔓 关闭"
        toggle_label = "🔓 关闭保护" if protect else "🔒 开启保护"
        msg_text += f"👤 **用户 ID:** `{owner}`\n└ 提取码: `{code}` | 文件数: `{count}` | 防转发: `{protect_label}`\n\n"
        inline_keyboard.append([
            InlineKeyboardButton("📥 提取", callback_data=f"get_{code}"),
            InlineKeyboardButton(toggle_label, callback_data=f"adm_toggle_{code}_{page}"),
            InlineKeyboardButton("🚫 删码", callback_data=f"adm_del_{code}_{page}")
        ])
    nav_row = []
    if page > 1: nav_row.append(InlineKeyboardButton("⬅️ 上一页", callback_data=f"adm_page_{page-1}"))
    if page < total_pages: nav_row.append(InlineKeyboardButton("下一页 ➡️", callback_data=f"adm_page_{page+1}"))
    if nav_row: inline_keyboard.append(nav_row)
    markup = InlineKeyboardMarkup(inline_keyboard)
    if is_new_message: await update.message.reply_text(msg_text, reply_markup=markup, parse_mode="Markdown")
    else: await update.callback_query.edit_message_text(msg_text, reply_markup=markup, parse_mode="Markdown")

async def send_batch_files(update: Update, context: ContextTypes.DEFAULT_TYPE, code: str, page: int = 1, user_id: int = None, screen_group: int = None):
    chat_id = update.effective_chat.id
    pack = await asyncio.to_thread(db.get_pack_by_code, code)

    if not pack:
        text = "❌ 提取码已失效或被删除。"
        if update.callback_query: await update.callback_query.message.reply_text(text)
        else: await update.message.reply_text(text)
        return

    if not user_id and update.effective_user:
        user_id = update.effective_user.id

    file_items = pack["files"]
    protect_content = pack.get("protect_content", False)  
    total_files = len(file_items)
    chunk_size = 10  
    total_pages = math.ceil(total_files / chunk_size)

    page = max(1, min(page, total_pages))
    
    max_buttons_per_screen = 15
    total_screen_groups = math.ceil(total_pages / max_buttons_per_screen)
    
    if screen_group is None:
        screen_group = (page - 1) // max_buttons_per_screen
    screen_group = max(0, min(screen_group, total_screen_groups - 1))

    start_idx = (page - 1) * chunk_size
    end_idx = min(start_idx + chunk_size, total_files)
    chunk = file_items[start_idx:end_idx]

    if page == 1 and user_id and not update.callback_query:
        await asyncio.to_thread(db.update_user_code_extraction, user_id, code)

    if update.callback_query:
        waiting_msg = await context.bot.send_message(
            chat_id=chat_id, 
            text=f"⏳ **正在准备第 {page}/{total_pages} 组文件，请等待 10 秒缓冲...**", 
            parse_mode="Markdown"
        )
        await asyncio.sleep(10.0)
        try:
            await waiting_msg.delete()
        except Exception:
            pass

    failed_count = 0
    try:
        if len(chunk) == 1:
            item = chunk[0]
            f_id = item.get("file_id")
            f_type = item.get("type", "document")
            try:
                if f_type == "photo": await context.bot.send_photo(chat_id=chat_id, photo=f_id, protect_content=protect_content)
                elif f_type == "video": await context.bot.send_video(chat_id=chat_id, video=f_id, protect_content=protect_content)
                elif f_type == "audio": await context.bot.send_audio(chat_id=chat_id, audio=f_id, protect_content=protect_content)
                elif f_type == "voice": await context.bot.send_voice(chat_id=chat_id, voice=f_id, protect_content=protect_content)
                else: await context.bot.send_document(chat_id=chat_id, document=f_id, protect_content=protect_content)
            except Exception as single_err:
                logger.warning(f"⚠️ 单文件发送失败已跳过 [{f_id}]: {single_err}")
                failed_count += 1
        else:
            media_group = []
            for item in chunk:
                f_id = item.get("file_id")
                f_type = item.get("type", "document")
                if not f_id: continue
                if f_type == "photo": media_group.append(InputMediaPhoto(media=f_id))
                elif f_type == "video": media_group.append(InputMediaVideo(media=f_id))
                elif f_type == "audio": media_group.append(InputMediaAudio(media=f_id))
                else: media_group.append(InputMediaDocument(media=f_id))

            if media_group:
                try:
                    await context.bot.send_media_group(chat_id=chat_id, media=media_group, protect_content=protect_content)
                except Exception as album_err:
                    logger.warning(f"⚠️ send_media_group 聚合发送失败: {album_err}，降级为逐个发送...")
                    for item in chunk:
                        f_id = item.get("file_id")
                        f_type = item.get("type", "document")
                        try:
                            if f_type == "photo": await context.bot.send_photo(chat_id=chat_id, photo=f_id, protect_content=protect_content)
                            elif f_type == "video": await context.bot.send_video(chat_id=chat_id, video=f_id, protect_content=protect_content)
                            elif f_type == "audio": await context.bot.send_audio(chat_id=chat_id, audio=f_id, protect_content=protect_content)
                            elif f_type == "voice": await context.bot.send_voice(chat_id=chat_id, voice=f_id, protect_content=protect_content)
                            else: await context.bot.send_document(chat_id=chat_id, document=f_id, protect_content=protect_content)
                        except Exception as item_err:
                            logger.warning(f"⚠️ 忽略失效文件继续发送 [{f_id}]: {item_err}")
                            failed_count += 1
    except Exception as e:
        logger.error(f"❌ 提取推送批次主逻辑异常: {e}")

    warning_suffix = f"\n⚠️ *(已检测TG标记问题文件已跳过 {failed_count} 个)*" if failed_count > 0 else ""

    buttons = []
    start_num = screen_group * max_buttons_per_screen + 1
    end_num = min(start_num + max_buttons_per_screen - 1, total_pages)
    
    current_row = []
    for p_num in range(start_num, end_num + 1):
        btn_text = f"[{p_num}]" if p_num == page else str(p_num)
        current_row.append(InlineKeyboardButton(btn_text, callback_data=f"sendpage_{code}_{p_num}_{screen_group}"))
        if len(current_row) == 5:
            buttons.append(current_row)
            current_row = []
    if current_row:
        buttons.append(current_row)

    block_nav_row = []
    if screen_group > 0:
        block_nav_row.append(InlineKeyboardButton("⬅️ 上一组数字", callback_data=f"block_{code}_{screen_group - 1}"))
    if screen_group < total_screen_groups - 1:
        block_nav_row.append(InlineKeyboardButton("下一组数字 ➡️", callback_data=f"block_{code}_{screen_group + 1}"))
    if block_nav_row:
        buttons.append(block_nav_row)

    buttons.append([InlineKeyboardButton("❌ 结束提取", callback_data="cancel_extract")])

    markup = InlineKeyboardMarkup(buttons)
    protect_label = "🔒 开启" if protect_content else "🔓 关闭"
    status_msg = (
        f"📦 **提取码：** `{code}`\n"
        f"🛡️️ **防转发保护：** `{protect_label}`\n"
        f"📊 **当前组进度：** 第 `{page}/{total_pages}` 页 (每组10个)\n"
        f"📁 **本次推送：** 第 {start_idx + 1} ~ {end_idx} 个文件（共 {total_files} 个）"
        f"{warning_suffix}"
    )

    await context.bot.send_message(chat_id=chat_id, text=status_msg, reply_markup=markup, parse_mode="Markdown")

async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query is None:
        return

    # Telegram 要求尽快确认按钮点击；必须放在数据库和群成员网络检查之前。
    # 每个 callback 只 answer 一次，避免 Query is too old / response timeout。
    try:
        await query.answer()
    except Exception as answer_error:
        logger.debug("Callback answer ignored: %s", answer_error)

    user = update.effective_user
    if not user:
        return
    user_id = user.id

    role = await asyncio.to_thread(get_user_role, user_id)
    if role == ROLE_BLACKLIST:
        await query.message.reply_text("🚫 你已被列入黑名单，无法使用机器人功能。")
        return
    if not await check_user_membership(update, context, role):
        return

    data = query.data
    is_admin = is_admin_user(user_id, role)

    if data == "clone_add_start":
        if is_admin:
            context.user_data["admin_state"] = "awaiting_clone_token"
            await query.message.reply_text(
                "➕ **添加克隆机器人引导**\n\n"
                "请把你在 @BotFather 那里新申请到的 **Bot Token** 直接发送给我：",
                parse_mode="Markdown"
            )
        else:
            await query.message.reply_text("⛔ 权限不足")
        return

    if data.startswith("clone_del_"):
        if is_admin:
            token_to_del = data[len("clone_del_"):]
            from bot import stop_single_cloned_bot
            await stop_single_cloned_bot(token_to_del)
            await asyncio.to_thread(db.delete_cloned_bot, token_to_del)
            await query.message.reply_text("✅ 已删除克隆 Bot 配置，并尝试停止正在运行的实例。", parse_mode="Markdown")
        else:
            await query.message.reply_text("⛔ 权限不足")
        return

    if data.startswith("remove_admin_"):
        if is_admin:
            target_admin_id = int(data.replace("remove_admin_", ""))
            await asyncio.to_thread(db.demote_admin, target_admin_id)
            await query.message.edit_text(f"✅ 已成功将用户 `{target_admin_id}` 移除管理员权限！", parse_mode="Markdown")
        else:
            await query.message.reply_text("⛔ 权限不足")
        return

    if data == "confirm_clear_all":
        if is_admin:
            success = await asyncio.to_thread(db.clear_all_file_bundles)
            if success:
                await query.message.edit_text("✅ **成功：** 已彻底清空所有生成的提取码与文件记录！", parse_mode="Markdown")
            else:
                await query.message.edit_text("❌ **失败：** 数据库清理出错，请检查日志。", parse_mode="Markdown")
        else:
            await query.message.reply_text("⛔ 权限不足")
        return

    if data == "cancel_clear_all":
        if is_admin:
            await query.message.edit_text("❌ 已取消清空操作。")
        else:
            await query.message.reply_text("⛔ 权限不足")
        return

    if data.startswith("sendpage_") and not is_admin:
        now = time.time()
        last_click = context.user_data.get("last_page_click_time", 0)
        cooldown = 10
        if now - last_click < cooldown:
            remaining = int(cooldown - (now - last_click))
            await query.message.reply_text(f"⏳ 正在接收或冷却中，请等待 {remaining} 秒后再点击！")
            return
        context.user_data["last_page_click_time"] = now


    if data.startswith("page_"):
        await render_my_files_page(update, context, user_id=user_id, page=int(data.split("_")[1]))
    elif data.startswith("adm_page_"):
        if is_admin:
            await render_admin_global_packs_page(update, context, page=int(data.split("_")[2]))

    elif data.startswith("del_"):
        _, code, current_page = data.split("_")
        await asyncio.to_thread(db.delete_pack_by_code, code)
        await query.message.reply_text(f"✅ 提取码 `{code}` 已成功删除！", parse_mode="Markdown")
        await render_my_files_page(update, context, user_id=user_id, page=int(current_page))

    elif data.startswith("adm_del_"):
        if is_admin:
            _, _, code, current_page = data.split("_")
            await asyncio.to_thread(db.delete_pack_by_code, code)
            await query.message.reply_text(f"👑 **管理员删码：** 提取码 `{code}` 已强行清空！", parse_mode="Markdown")
            await render_admin_global_packs_page(update, context, page=int(current_page))

    elif data.startswith("toggle_"):
        _, code, current_page = data.split("_")
        pack = await asyncio.to_thread(db.get_pack_by_code, code)
        if pack and int(pack.get("owner_id") or 0) == user_id:
            new_status = not pack.get("protect_content", False)
            changed = await asyncio.to_thread(db.update_user_pack_protect_status, user_id, code, new_status)
            if changed:
                await query.message.reply_text(f"✅ 提取码 `{code}` 的防转发保护已更新为：`{'开启' if new_status else '关闭'}`", parse_mode="Markdown")
        else:
            await query.message.reply_text("❌ 操作失败：该提取码不属于你，或已经不存在。")
        await render_my_files_page(update, context, user_id=user_id, page=int(current_page))

    elif data.startswith("adm_toggle_"):
        if is_admin:
            _, _, code, current_page = data.split("_")
            pack = await asyncio.to_thread(db.get_pack_by_code, code)
            if pack:
                new_status = not pack.get("protect_content", False)
                await asyncio.to_thread(db.update_pack_protect_status, code, new_status)
                await query.message.reply_text(f"👑 **管理员操作**：提取码 `{code}` 的防转发保护已更新为：`{'开启' if new_status else '关闭'}`", parse_mode="Markdown")
            await render_admin_global_packs_page(update, context, page=int(current_page))

    elif data.startswith("get_"):
        code = data.split("_")[1]
        if not is_admin:
            is_cd, remaining_sec = await asyncio.to_thread(db.check_user_code_cooldown, user_id, code, hours=2)
            if is_cd:
                mins = math.ceil(remaining_sec / 60)
                await query.message.reply_text(f"⏳ **提取码冷却中**\n\n该提取码 `{code}` 在 2 小时内已被提取过！\n请等待 **{mins} 分钟** 后再试。", parse_mode="Markdown")
                return
        await send_batch_files(update, context, code=code, page=1, user_id=user_id, screen_group=0)

    elif data.startswith("sendpage_"):
        _, code, page_str, screen_group_str = data.split("_")
        # 不提前移除分页键盘：即使发送失败，用户仍可继续操作。
        await send_batch_files(update, context, code=code, page=int(page_str), user_id=user_id, screen_group=int(screen_group_str))

    elif data.startswith("block_"):
        _, code, screen_group_str = data.split("_")
        screen_group = int(screen_group_str)
        
        pack = await asyncio.to_thread(db.get_pack_by_code, code)
        if not pack:
            await query.message.edit_text("❌ 提取码已失效或被删除。")
            return
            
        total_files = len(pack["files"])
        total_pages = math.ceil(total_files / 10)
        max_buttons_per_screen = 15
        total_screen_groups = math.ceil(total_pages / max_buttons_per_screen)
        screen_group = max(0, min(screen_group, total_screen_groups - 1))
        
        start_num = screen_group * max_buttons_per_screen + 1
        end_num = min(start_num + max_buttons_per_screen - 1, total_pages)
        
        buttons = []
        current_row = []
        for p_num in range(start_num, end_num + 1):
            current_row.append(InlineKeyboardButton(str(p_num), callback_data=f"sendpage_{code}_{p_num}_{screen_group}"))
            if len(current_row) == 5:
                buttons.append(current_row)
                current_row = []
        if current_row:
            buttons.append(current_row)

        block_nav_row = []
        if screen_group > 0:
            block_nav_row.append(InlineKeyboardButton("⬅️ 上一组数字", callback_data=f"block_{code}_{screen_group - 1}"))
        if screen_group < total_screen_groups - 1:
            block_nav_row.append(InlineKeyboardButton("下一组数字 ➡️", callback_data=f"block_{code}_{screen_group + 1}"))
        if block_nav_row:
            buttons.append(block_nav_row)

        buttons.append([InlineKeyboardButton("❌ 结束提取", callback_data="cancel_extract")])
        
        try:
            await query.message.edit_text(
                f"📦 **提取码：** `{code}`\n"
                f"🎛️ 当前数字面板已切换为：第 `{start_num} ~ {end_num}` 页\n"
                f"💡 请直接点击下方数字按钮查看对应页码：",
                reply_markup=InlineKeyboardMarkup(buttons),
                parse_mode="Markdown"
            )
        except Exception:
            pass

    elif data == "cancel_extract":
        await query.message.edit_text("❌ 已结束本次文件提取。")