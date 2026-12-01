import os
import base64
import hashlib
import sqlite3
import uuid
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
SALT = os.getenv("WHISPER_SALT", "RedSourceWhisperSalt_2026")
SECRET_KEY = os.getenv("WHISPER_SECRET_KEY", "DefaultWhisperSecretKey_2026")

DB_PATH = "whispers_full.db"

fernet_key = base64.urlsafe_b64encode(hashlib.sha256(SECRET_KEY.encode("utf-8")).digest())
cipher = Fernet(fernet_key)

app = Client(
    "WhisperBotFullSession",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    in_memory=True,
)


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
            recipient_id INTEGER NOT NULL,
            recipient_hash TEXT NOT NULL,
            encrypted_message TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()
    conn.close()


def save_whisper(whisper_id: str, sender_id: int, recipient_id: int, plain_message: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT OR REPLACE INTO whispers (
            whisper_id, sender_id, sender_hash, recipient_id, recipient_hash, encrypted_message, is_read
        )
        VALUES (?, ?, ?, ?, ?, ?, 0)
        """,
        (
            whisper_id,
            sender_id,
            hash_id(sender_id),
            recipient_id,
            hash_id(recipient_id),
            encrypt_text(plain_message),
        ),
    )
    conn.commit()
    conn.close()


def get_whisper(whisper_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT sender_id, sender_hash, recipient_id, recipient_hash, encrypted_message, is_read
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
    cursor.execute("UPDATE whispers SET is_read = 1 WHERE whisper_id = ?", (whisper_id,))
    conn.commit()
    conn.close()


def delete_whisper(whisper_id: str):
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM whispers WHERE whisper_id = ?", (whisper_id,))
    conn.commit()
    conn.close()


async def resolve_target_user(client: Client, target_input: str):
    cleaned = target_input.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    try:
        if cleaned.isdigit() or (cleaned.startswith("-") and cleaned[1:].isdigit()):
            user = await client.get_users(int(cleaned))
        else:
            user = await client.get_users(cleaned)
        if isinstance(user, list):
            return user[0] if user else None
        return user
    except Exception:
        return None


# ==========================================
# 3. أوامر الخاص والـ Inline Mode
# ==========================================
@app.on_message(filters.command("start") & filters.private)
async def start_whisper_bot(_, message):
    bot_me = await app.get_me()
    args = message.command[1] if len(message.command) > 1 else ""

    if args.startswith("reply_"):
        target_id = args.replace("reply_", "")
        await message.reply_text(
            f"<b>💬 للرد على الهمسة، اكتب في أي محادثة:</b>\n"
            f"<code>@{bot_me.username} نص_الرد {target_id}</code>"
        )
        return

    text = (
        "<b>مرحباً بك في بوت الهمسات السرية 🔒</b>\n\n"
        "لإرسال همسة خاصة لشخص داخل أي مجموعة أو محادثة، اكتب:\n"
        f"<code>@{bot_me.username} نص الهمسة @username_أو_ID</code>\n\n"
        "<b>مثال:</b>\n"
        f"<code>@{bot_me.username} شلونك اليوم؟ @Y7Y2Y</code>\n\n"
        "• المعرفات مشفرة بـ <b>SHA-256</b> والنص مشفر بـ <b>Fernet</b>.\n"
        "• لا يقرأ الهمسة سوى <b>المرسل</b> و<b>المستلم المحدد</b> فقط."
    )
    await message.reply_text(text)


@app.on_inline_query()
async def handle_whisper_inline(_, inline_query):
    query_text = (inline_query.query or "").strip()
    sender = inline_query.from_user

    if not query_text:
        await inline_query.answer(
            results=[
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title="اكتب الهمسة متبوعة بـ @المعرف أو الآيدي",
                    description="مثال: مرحباً بك @username أو 123456789",
                    input_message_content=InputTextMessageContent(
                        "<b>طريقة الاستخدام:</b> اكتب الهمسة ثم مسافة ثم معرف أو آيدي المستلم."
                    ),
                )
            ],
            cache_time=1,
            is_personal=True,
        )
        return

    parts = query_text.rsplit(maxsplit=1)
    if len(parts) < 2:
        await inline_query.answer(
            results=[
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title="تنسيق غير مكتمل",
                    description="يجب كتابة نص الهمسة ثم @المعرف أو الآيدي في النهاية.",
                    input_message_content=InputTextMessageContent(
                        "<b>تنبيه:</b> يرجى كتابة نص الهمسة متبوعاً بـ <code>@username</code> أو رقم الآيدي."
                    ),
                )
            ],
            cache_time=1,
            is_personal=True,
        )
        return

    whisper_body, target_token = parts[0].strip(), parts[1].strip()
    if not whisper_body:
        await inline_query.answer(results=[], cache_time=1, is_personal=True)
        return

    recipient = await resolve_target_user(app, target_token)
    if not recipient or recipient.is_bot:
        await inline_query.answer(
            results=[
                InlineQueryResultArticle(
                    id=str(uuid.uuid4()),
                    title="لم يتم العثور على مستلم صالح",
                    description=f"تعذر التحقق من الحساب: {target_token}",
                    input_message_content=InputTextMessageContent(
                        f"<b>خطأ:</b> لم يتم العثور على مستخدم صالح بالمعرف <code>{target_token}</code>."
                    ),
                )
            ],
            cache_time=1,
            is_personal=True,
        )
        return

    whisper_id = str(uuid.uuid4())
    save_whisper(whisper_id, sender.id, recipient.id, whisper_body)

    bot_me = await app.get_me()
    recipient_name = recipient.first_name or "المستخدم"
    sender_name = sender.first_name or "المرسل"

    public_caption = (
        f"<b>🔒 همسة سرية موجهة إلى:</b> <b>{recipient_name}</b>\n"
        f"<b>من:</b> <b>{sender_name}</b>\n\n"
        "<i>هذه الهمسة مخصصة للشخص المحدد فقط ولا يمكن لغيره فتحها.</i>"
    )

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "👁️ قراءة الهمسة",
                    callback_data=f"read_whisper:{whisper_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    "↩️ رد سريع",
                    url=f"https://t.me/{bot_me.username}?start=reply_{sender.id}",
                ),
                InlineKeyboardButton(
                    "🗑️ حذف بعد القراءة",
                    callback_data=f"del_whisper:{whisper_id}",
                ),
            ],
        ]
    )

    await inline_query.answer(
        results=[
            InlineQueryResultArticle(
                id=whisper_id,
                title=f"إرسال همسة إلى {recipient_name}",
                description=f"الرسالة: {whisper_body[:45]}{'...' if len(whisper_body) > 45 else ''}",
                input_message_content=InputTextMessageContent(public_caption),
                reply_markup=keyboard,
            )
        ],
        cache_time=1,
        is_personal=True,
    )


# ==========================================
# 4. قراءة وحذف الهمسة وإشعارات المرسل
# ==========================================
@app.on_callback_query(filters.regex(r"^read_whisper:(.+)$"))
async def on_read_whisper(_, callback_query):
    whisper_id = callback_query.matches[0].group(1)
    viewer = callback_query.from_user
    viewer_hash = hash_id(viewer.id)

    record = get_whisper(whisper_id)
    if not record:
        await callback_query.answer(
            "⚠️ هذه الهمسة غير موجودة أو تم حذفها.",
            show_alert=True,
        )
        return

    sender_id, sender_hash, recipient_id, recipient_hash, encrypted_message, is_read = record

    if viewer_hash not in (sender_hash, recipient_hash):
        await callback_query.answer(
            "🚫 عذراً، هذه الهمسة ليست لك ولا يحق لك قراءتها!",
            show_alert=True,
        )
        return

    try:
        message_text = decrypt_text(encrypted_message)
    except Exception:
        await callback_query.answer("⚠️ تعذر فك تشفير الهمسة.", show_alert=True)
        return

    is_recipient = viewer_hash == recipient_hash
    role_label = "المستلم" if is_recipient else "المرسل"

    if is_recipient and not is_read:
        mark_whisper_read(whisper_id)
        try:
            await app.send_message(
                sender_id,
                f"<b>✅ تمت قراءة همستك!</b>\n\n<b>المستلم:</b> {viewer.first_name} (<code>{viewer.id}</code>)",
            )
        except Exception:
            pass

    alert_text = f"📩 همسة ({role_label}):\n\n{message_text}"
    if len(alert_text) <= 200:
        await callback_query.answer(alert_text, show_alert=True)
    else:
        await callback_query.answer("تم إرسال الهمسة إلى رسائلك الخاصة 🔒", show_alert=False)
        try:
            await app.send_message(
                viewer.id,
                f"<b>📩 همسة سرية ({role_label}):</b>\n\n<blockquote>{message_text}</blockquote>",
            )
        except Exception:
            await callback_query.answer(
                "⚠️ افتح محادثة خاصة مع البوت أولاً ليتمكن من إرسال الهمسة الطويلة لك.",
                show_alert=True,
            )


@app.on_callback_query(filters.regex(r"^del_whisper:(.+)$"))
async def on_delete_whisper(_, callback_query):
    whisper_id = callback_query.matches[0].group(1)
    viewer = callback_query.from_user
    viewer_hash = hash_id(viewer.id)

    record = get_whisper(whisper_id)
    if not record:
        await callback_query.answer("⚠️ الهمسة محذوفة مسبقاً.", show_alert=True)
        return

    _, sender_hash, _, recipient_hash, _, _ = record
    if viewer_hash not in (sender_hash, recipient_hash):
        await callback_query.answer("🚫 لا تملك صلاحية حذف هذه الهمسة.", show_alert=True)
        return

    delete_whisper(whisper_id)
    await callback_query.answer("🗑️ تم حذف الهمسة من قاعدة البيانات.", show_alert=True)
    try:
        await callback_query.edit_message_text(
            "<b>🗑️ تم حذف هذه الهمسة السرية.</b>"
        )
    except Exception:
        pass


# ==========================================
# 5. التشغيل
# ==========================================
if __name__ == "__main__":
    init_db()
    print("Full Whisper Bot is starting...")
    app.run()
