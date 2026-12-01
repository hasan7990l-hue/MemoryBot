import os
import re
import asyncio
import uuid
import base64
import hashlib
import sqlite3
from datetime import datetime
from dotenv import load_dotenv
from cryptography.fernet import Fernet
from pyrogram import Client, filters
from pyrogram.types import (
    InlineQueryResultArticle,
    InputTextMessageContent,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

# ==========================================
# 1. الإعدادات والتشفير
# ==========================================
load_dotenv()

API_ID = int(os.getenv("API_ID", 0))
API_HASH = os.getenv("API_HASH", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", 0))
BOT_CHANNEL = os.getenv("BOT_CHANNEL", "@Eror_7").strip()
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "Y7Y2Y").strip().lstrip("@")
WELCOME_MEDIA = os.getenv("WELCOME_MEDIA", "").strip()
SALT = os.getenv("WHISPER_SALT", "RedSourceWhisperSalt_2026")
SECRET_KEY = os.getenv("WHISPER_SECRET_KEY", "DefaultWhisperSecretKey_2026")

DB_PATH = "whispers_pro.db"

if not API_ID or not API_HASH or not BOT_TOKEN:
    raise RuntimeError("يرجى ضبط API_ID و API_HASH و BOT_TOKEN في ملف .env أو متغيرات البيئة.")

fernet_key = base64.urlsafe_b64encode(hashlib.sha256(SECRET_KEY.encode("utf-8")).digest())
cipher = Fernet(fernet_key)

app = Client(
    "WhisperBotProSession",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    in_memory=True,
)

PENDING_STATES = {}


# ==========================================
# 2. دوال التشفير وقاعدة بيانات SQLite
# ==========================================
def hash_id(user_id: int) -> str:
    raw = f"{SALT}:{user_id}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def encrypt_text(plain_text: str) -> str:
    return cipher.encrypt(plain_text.encode("utf-8")).decode("utf-8")


def decrypt_text(encrypted_text: str) -> str:
    return cipher.decrypt(encrypted_text.encode("utf-8")).decode("utf-8")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS whispers (
            whisper_id TEXT PRIMARY KEY,
            sender_id INTEGER NOT NULL,
            sender_hash TEXT NOT NULL,
            sender_name TEXT NOT NULL,
            recipient_id INTEGER NOT NULL,
            recipient_hash TEXT NOT NULL,
            recipient_name TEXT NOT NULL,
            encrypted_message TEXT NOT NULL,
            delete_after_read INTEGER DEFAULT 0,
            is_read INTEGER DEFAULT 0,
            read_at TEXT,
            created_at TEXT NOT NULL
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS blocked_senders (
            user_id INTEGER NOT NULL,
            blocked_user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, blocked_user_id)
        )
        """
    )

    conn.commit()
    conn.close()


def is_user_blocked(owner_id: int, sender_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM blocked_senders WHERE user_id = ? AND blocked_user_id = ?",
        (owner_id, sender_id),
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None


def toggle_block_user(owner_id: int, target_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM blocked_senders WHERE user_id = ? AND blocked_user_id = ?",
        (owner_id, target_id),
    )
    exists = cursor.fetchone() is not None
    if exists:
        cursor.execute(
            "DELETE FROM blocked_senders WHERE user_id = ? AND blocked_user_id = ?",
            (owner_id, target_id),
        )
        blocked = False
    else:
        cursor.execute(
            "INSERT OR REPLACE INTO blocked_senders (user_id, blocked_user_id, created_at) VALUES (?, ?, ?)",
            (owner_id, target_id, datetime.utcnow().isoformat()),
        )
        blocked = True
    conn.commit()
    conn.close()
    return blocked


def save_whisper(
    whisper_id: str,
    sender_id: int,
    sender_name: str,
    recipient_id: int,
    recipient_name: str,
    plain_message: str,
    delete_after_read: bool = False,
):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT OR REPLACE INTO whispers (
            whisper_id, sender_id, sender_hash, sender_name,
            recipient_id, recipient_hash, recipient_name,
            encrypted_message, delete_after_read, is_read, read_at, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?)
        """,
        (
            whisper_id,
            sender_id,
            hash_id(sender_id),
            sender_name,
            recipient_id,
            hash_id(recipient_id),
            recipient_name,
            encrypt_text(plain_message),
            1 if delete_after_read else 0,
            datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
        ),
    )
    conn.commit()
    conn.close()


def get_whisper(whisper_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT whisper_id, sender_id, sender_hash, sender_name,
               recipient_id, recipient_hash, recipient_name,
               encrypted_message, delete_after_read, is_read, read_at, created_at
        FROM whispers
        WHERE whisper_id = ?
        """,
        (whisper_id,),
    )
    row = cursor.fetchone()
    conn.close()
    return row


def mark_whisper_read(whisper_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE whispers SET is_read = 1, read_at = ? WHERE whisper_id = ?",
        (datetime.utcnow().strftime("%Y-%m-%d %H:%M"), whisper_id),
    )
    conn.commit()
    conn.close()


def delete_whisper(whisper_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM whispers WHERE whisper_id = ?", (whisper_id,))
    conn.commit()
    conn.close()


def get_user_whispers(user_id: int, limit: int = 8):
    u_hash = hash_id(user_id)
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT whisper_id, recipient_name, is_read, delete_after_read, created_at
        FROM whispers
        WHERE sender_hash = ?
        ORDER BY rowid DESC
        LIMIT ?
        """,
        (u_hash, limit),
    )
    rows = cursor.fetchall()
    conn.close()
    return rows


# ==========================================
# 3. الدوال المساعدة، التاك، وجلب القناة
# ==========================================
def link_mention(user_id: int, name: str) -> str:
    safe_name = (name or "User").replace("<", "&lt;").replace(">", "&gt;")
    return f'<a href="tg://user?id={user_id}">{safe_name}</a>'


async def safe_delete_message(message):
    if message:
        try:
            await message.delete()
        except Exception:
            pass


async def edit_by_delete(client: Client, chat_id: int, old_message, text: str, reply_markup=None):
    await safe_delete_message(old_message)
    if WELCOME_MEDIA:
        try:
            return await client.send_photo(
                chat_id=chat_id,
                photo=WELCOME_MEDIA,
                caption=text,
                reply_markup=reply_markup,
            )
        except Exception:
            pass
    return await client.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=reply_markup,
    )


async def get_real_channel_info(client: Client):
    if not BOT_CHANNEL:
        return None, None
    target = BOT_CHANNEL
    if not target.startswith("@") and not re.fullmatch(r"-?\d+", target):
        target = "@" + target
    try:
        chat = await client.get_chat(target)
        title = chat.title or "Bot Channel"
        if chat.username:
            url = f"https://t.me/{chat.username}"
        elif getattr(chat, "invite_link", None):
            url = chat.invite_link
        elif str(chat.id).startswith("-100"):
            url = f"https://t.me/c/{str(chat.id)[4:]}/1"
        else:
            url = None
        return title, url
    except Exception:
        return None, None


async def resolve_target_user(client: Client, target_input: str):
    cleaned = target_input.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    try:
        if re.fullmatch(r"-?\d+", cleaned):
            user = await client.get_users(int(cleaned))
        else:
            user = await client.get_users(cleaned)
        if isinstance(user, list):
            return user[0] if user else None
        return user
    except Exception:
        return None


def parse_inline_whisper_query(raw_query: str):
    text = raw_query.strip()
    delete_after_read = False

    if text.startswith("!"):
        delete_after_read = True
        text = text[1:].strip()

    if not text:
        return None, None, delete_after_read

    parts = text.rsplit(maxsplit=1)
    if len(parts) < 2:
        return None, None, delete_after_read

    body, target = parts[0].strip(), parts[1].strip()
    if not body or not target:
        return None, None, delete_after_read

    return body, target, delete_after_read


async def get_main_menu_keyboard(client: Client):
    rows = [
        [
            InlineKeyboardButton("همساتي المرسلة", callback_data="my_whispers"),
            InlineKeyboardButton("إدارة المحظورين", callback_data="manage_blocks"),
        ],
        [
            InlineKeyboardButton("دليل الاستخدام", callback_data="how_to_use"),
            InlineKeyboardButton("الدعم الفني", callback_data="support_menu"),
        ],
    ]
    ch_title, ch_url = await get_real_channel_info(client)
    if ch_title and ch_url:
        rows.append([InlineKeyboardButton(ch_title, url=ch_url)])
    return InlineKeyboardMarkup(rows)


def build_welcome_text(user, bot_username: str) -> str:
    user_tag = link_mention(user.id, user.first_name or "User")
    return (
        f"مرحباً بك {user_tag} 👋\n\n"
        f"أنت الآن في بوت <b>الهمسات السرية</b>.\n"
        f"يمكنك إرسال همساتك بسرية تامة عبر البوت في الوضع المضمّن (Inline).\n\n"
        f"استخدم الأزرار أدناه للتنقل واستكشاف ميزات البوت."
    )


async def schedule_auto_delete_message(client: Client, chat_id: int, message_id: int, delay: int = 8):
    await asyncio.sleep(delay)
    try:
        await client.delete_messages(chat_id=chat_id, message_ids=message_id)
    except Exception:
        pass


# ==========================================
# 4. أوامر الخاص والرد والحظر
# ==========================================
@app.on_message(filters.command("start") & filters.private)
async def start_whisper_bot(client, message):
    uid = message.from_user.id
    bot_me = await client.get_me()
    await safe_delete_message(message)

    welcome_text = build_welcome_text(message.from_user, bot_me.username)
    kb = await get_main_menu_keyboard(client)
    await edit_by_delete(client, uid, None, welcome_text, reply_markup=kb)


@app.on_message(filters.command("cancel") & filters.private)
async def cancel_pending_action(client, message):
    uid = message.from_user.id
    bot_me = await client.get_me()
    await safe_delete_message(message)
    PENDING_STATES.pop(uid, None)

    text = "تم الغاء العملية الجارية\n\n" + build_welcome_text(message.from_user, bot_me.username)
    kb = await get_main_menu_keyboard(client)
    await edit_by_delete(client, uid, None, text, reply_markup=kb)


@app.on_message(filters.text & filters.private & ~filters.command(["start", "cancel"]))
async def handle_private_pending_states(client, message):
    uid = message.from_user.id
    state = PENDING_STATES.get(uid)
    if not state:
        return

    action = state.get("action")
    user_text = message.text.strip()
    bot_me = await client.get_me()

    await safe_delete_message(message)

    if action == "block_toggle":
        PENDING_STATES.pop(uid, None)
        target_user = await resolve_target_user(client, user_text)
        if not target_user or target_user.is_bot:
            err_text = "لم يتم العثور على مستخدم صالح\nارسل @username او الايدي الرقمي"
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
            await edit_by_delete(client, uid, None, err_text, reply_markup=kb)
            return

        now_blocked = toggle_block_user(uid, target_user.id)
        target_tag = link_mention(target_user.id, target_user.first_name or "User")
        status_label = "تم حظر" if now_blocked else "تم الغاء حظر"
        res_text = f"{status_label} {target_tag}\nالايدي: <code>{target_user.id}</code>"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
        await edit_by_delete(client, uid, None, res_text, reply_markup=kb)

    elif action == "support_ticket":
        PENDING_STATES.pop(uid, None)
        sender_tag = link_mention(uid, message.from_user.first_name or "User")
        if OWNER_ID:
            try:
                await client.send_message(
                    OWNER_ID,
                    f"رسالة دعم فني جديدة\nمن: {sender_tag}\nالايدي: <code>{uid}</code>\nالنص: {user_text}",
                )
            except Exception:
                pass
        done_text = f"تم ارسال رسالتك الى الدعم الفني بنجاح\nالمرسل: {sender_tag}"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
        await edit_by_delete(client, uid, None, done_text, reply_markup=kb)


# ==========================================
# 5. نظام الـ Inline Mode (كليشة إنكليزية مختصرة)
# ==========================================
@app.on_inline_query()
async def handle_whisper_inline(client, inline_query):
    raw_query = inline_query.query or ""
    sender = inline_query.from_user
    bot_me = await client.get_me()

    if not raw_query.strip():
        await inline_query.answer(
            results=[
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title="اكتب الهمسة ثم @المعرف او الايدي",
                    description=f"@{bot_me.username} message @username",
                    input_message_content=InputTextMessageContent(
                        "Whisper format: message @username_or_id"
                    ),
                )
            ],
            cache_time=1,
            is_personal=True,
        )
        return

    whisper_body, target_token, delete_after_read = parse_inline_whisper_query(raw_query)
    if not whisper_body or not target_token:
        await inline_query.answer(
            results=[
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title="تنسيق غير مكتمل",
                    description="اكتب نص الهمسة ثم مسافة ثم @المعرف او الايدي",
                    input_message_content=InputTextMessageContent(
                        "Invalid format. Use: message @username_or_id"
                    ),
                )
            ],
            cache_time=1,
            is_personal=True,
        )
        return

    recipient = await resolve_target_user(client, target_token)
    if not recipient or recipient.is_bot:
        await inline_query.answer(
            results=[
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title="لم يتم العثور على مستلم صالح",
                    description=f"Target not found: {target_token}",
                    input_message_content=InputTextMessageContent(
                        f"Recipient not found: <code>{target_token}</code>"
                    ),
                )
            ],
            cache_time=1,
            is_personal=True,
        )
        return

    if is_user_blocked(recipient.id, sender.id):
        await inline_query.answer(
            results=[
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title="تعذر ارسال الهمسة",
                    description="Recipient blocked whispers from you",
                    input_message_content=InputTextMessageContent(
                        "Whisper blocked by recipient."
                    ),
                )
            ],
            cache_time=1,
            is_personal=True,
        )
        return

    whisper_id = str(uuid.uuid4())
    sender_name = sender.first_name or "Sender"
    recipient_name = recipient.first_name or "Recipient"

    save_whisper(
        whisper_id=whisper_id,
        sender_id=sender.id,
        sender_name=sender_name,
        recipient_id=recipient.id,
        recipient_name=recipient_name,
        plain_message=whisper_body,
        delete_after_read=delete_after_read,
    )

    recipient_tag = link_mention(recipient.id, recipient_name)
    sender_tag = link_mention(sender.id, sender_name)

    public_caption = (
        f"Secret whisper to {recipient_tag}\n"
        f"From {sender_tag}"
    )

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Open Whisper",
                    callback_data=f"read_whisper:{whisper_id}",
                )
            ]
        ]
    )

    await inline_query.answer(
        results=[
            InlineQueryResultArticle(
                id=whisper_id,
                title=f"Whisper to {recipient_name}",
                description=f"{whisper_body[:50]}{'...' if len(whisper_body) > 50 else ''}",
                input_message_content=InputTextMessageContent(public_caption),
                reply_markup=keyboard,
            )
        ],
        cache_time=1,
        is_personal=True,
    )


# ==========================================
# 6. القراءة، تعديل الكليشة وحذفها، والأزرار
# ==========================================
@app.on_callback_query(filters.regex(r"^read_whisper:(.+)$"))
async def on_read_whisper(client, callback_query):
    whisper_id = callback_query.matches[0].group(1)
    viewer = callback_query.from_user
    viewer_hash = hash_id(viewer.id)

    record = get_whisper(whisper_id)
    if not record:
        await callback_query.answer(
            "Whisper not found or already deleted.",
            show_alert=True,
        )
        return

    (
        _,
        sender_id,
        sender_hash,
        sender_name,
        recipient_id,
        recipient_hash,
        recipient_name,
        encrypted_message,
        delete_after_read,
        is_read,
        _,
        _,
    ) = record

    if viewer_hash not in (sender_hash, recipient_hash):
        await callback_query.answer(
            "This whisper is not for you.",
            show_alert=True,
        )
        return

    try:
        message_text = decrypt_text(encrypted_message)
    except Exception:
        await callback_query.answer("Failed to decrypt whisper.", show_alert=True)
        return

    is_recipient = viewer_hash == recipient_hash
    if is_recipient and not is_read:
        mark_whisper_read(whisper_id)
        try:
            reader_tag = link_mention(viewer.id, viewer.first_name or recipient_name)
            await client.send_message(
                sender_id,
                f"تمت قراءة همستك\nبواسطة: {reader_tag}",
            )
        except Exception:
            pass

    if len(message_text) <= 170:
        await callback_query.answer(message_text, show_alert=True)
    else:
        await callback_query.answer("Sent to your private chat.", show_alert=False)
        try:
            await client.send_message(viewer.id, message_text)
        except Exception:
            await callback_query.answer(
                "Open private chat with the bot first.",
                show_alert=True,
            )

    target_tag = link_mention(recipient_id, recipient_name)
    opened_text = f"Whisper opened by {target_tag}"

    try:
        if callback_query.message:
            await callback_query.message.edit_text(opened_text, reply_markup=None)
            asyncio.create_task(
                schedule_auto_delete_message(
                    client,
                    callback_query.message.chat.id,
                    callback_query.message.id,
                    delay=6,
                )
            )
        elif callback_query.inline_message_id:
            await client.edit_inline_text(
                inline_message_id=callback_query.inline_message_id,
                text=opened_text,
                reply_markup=None,
            )
    except Exception:
        pass

    if is_recipient and delete_after_read:
        delete_whisper(whisper_id)


@app.on_callback_query(filters.regex(r"^my_whispers$"))
async def on_my_whispers(client, callback_query):
    uid = callback_query.from_user.id
    rows = get_user_whispers(uid)
    await callback_query.answer()

    if not rows:
        text = "لا توجد همسات مرسلة مسجلة لك حتى الان"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
        await edit_by_delete(client, uid, callback_query.message, text, reply_markup=kb)
        return

    lines = ["همساتي المرسلة"]
    for idx, (_, r_name, is_read, del_after, created_at) in enumerate(rows, start=1):
        if del_after and is_read:
            status = "مقروءة ومحذوفة"
        elif is_read:
            status = "مقروءة"
        else:
            status = "غير مقروءة"
        lines.append(f"{idx}. {r_name} | {status} | {created_at}")

    kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
    await edit_by_delete(client, uid, callback_query.message, "\n".join(lines), reply_markup=kb)


@app.on_callback_query(filters.regex(r"^manage_blocks$"))
async def on_manage_blocks(client, callback_query):
    uid = callback_query.from_user.id
    PENDING_STATES[uid] = {"action": "block_toggle"}
    await callback_query.answer()

    text = (
        "ادارة المحظورين\n"
        "ارسل @username او الايدي الرقمي لحظره او فك الحظر عنه\n"
        "ارسل /cancel للالغاء"
    )
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
    await edit_by_delete(client, uid, callback_query.message, text, reply_markup=kb)


@app.on_callback_query(filters.regex(r"^how_to_use$"))
async def on_how_to_use(client, callback_query):
    uid = callback_query.from_user.id
    bot_me = await client.get_me()
    await callback_query.answer()

    text = (
        "📚 <b>دليل الاستخدام</b>\n\n"
        "لإرسال همسة سرية، اتبع الخطوات التالية:\n\n"
        f"1️⃣ اكتب في أي محادثة: <code>@{bot_me.username}</code> ثم مسافة.\n"
        "2️⃣ سيظهر لك خيار الإرسال، اكتب نص الهمسة ثم مسافة ثم معرف المستلم أو الآيدي.\n"
        "   مثال: <code>مرحباً @username</code>\n\n"
        f"3️⃣ لإرسال همسة تلقائي الحذف بعد القراءة، ضع علامة تعجب (!) قبل النص:\n"
        f"   مثال: <code>! مرحباً @username</code>\n\n"
        "4️⃣ اضغط على زر <b>Open Whisper</b> لقراءة الهمسة.\n\n"
        "🔒 جميع الهمسات مشفرة ولا يمكن لأحد قراءتها سوى المستلم."
    )
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
    await edit_by_delete(client, uid, callback_query.message, text, reply_markup=kb)


@app.on_callback_query(filters.regex(r"^support_menu$"))
async def on_support_menu(client, callback_query):
    uid = callback_query.from_user.id
    await callback_query.answer()

    if SUPPORT_USERNAME:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("مراسلة الدعم الفني", url=f"https://t.me/{SUPPORT_USERNAME}")],
                [InlineKeyboardButton("رجوع", callback_data="back_home")],
            ]
        )
        text = "الدعم الفني\nيمكنك التواصل مباشرة عبر الزر ادناه"
        await edit_by_delete(client, uid, callback_query.message, text, reply_markup=kb)
    else:
        PENDING_STATES[uid] = {"action": "support_ticket"}
        text = "الدعم الفني\nاكتب رسالتك الان ليتم ارسالها الى المطور\nارسل /cancel للالغاء"
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("رجوع", callback_data="back_home")]])
        await edit_by_delete(client, uid, callback_query.message, text, reply_markup=kb)


@app.on_callback_query(filters.regex(r"^back_home$"))
async def on_back_home(client, callback_query):
    uid = callback_query.from_user.id
    bot_me = await client.get_me()
    await callback_query.answer()
    PENDING_STATES.pop(uid, None)

    welcome_text = build_welcome_text(callback_query.from_user, bot_me.username)
    await edit_by_delete(client, uid, callback_query.message, welcome_text, reply_markup=await get_main_menu_keyboard(client))


# ==========================================
# 7. التشغيل
# ==========================================
if __name__ == "__main__":
    init_db()
    print("Whisper Bot Pro is starting...")
    app.run()
