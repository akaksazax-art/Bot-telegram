import asyncio
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery, FSInputFile, InlineKeyboardButton,
    InlineKeyboardMarkup, Message,
)
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.client.telegram import TelegramAPIServer
from aiogram.client.session.aiohttp import AiohttpSession

from config import config
from db import Database
from storage import Storage

# ============ Logging ============
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    handlers=[
        logging.FileHandler("bot.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("storagebot")

# ============ Helpers ============
BLOCKED_EXT = {".exe", ".bat", ".cmd", ".msi", ".dll", ".scr", ".com"}

def human_size(b: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024:
            return f"{b:.2f} {unit}"
        b /= 1024
    return f"{b:.2f} PB"

def sanitize(name: str) -> str:
    name = name.strip().replace("\x00", "")
    name = "".join(c for c in name if c.isprintable())
    return name[:200] or "file"

def is_blocked(name: str) -> bool:
    return Path(name).suffix.lower() in BLOCKED_EXT

# ============ Bot ============
session = None
if config.local_api_url:
    session = AiohttpSession(api=TelegramAPIServer.from_base(config.local_api_url))
    log.info("🌐 Using Local Bot API: %s", config.local_api_url)

bot = Bot(token=config.bot_token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
db = Database(config.db_path)
storage = Storage(config.storage_dir)

# ============ Middleware ============
class UserMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        if hasattr(event, "from_user") and event.from_user:
            user = await db.ensure_user(event.from_user.id, config.default_quota)
            if user["banned"]:
                if isinstance(event, Message):
                    await event.answer("🚫 نتا محظور من البوت.")
                return
        return await handler(event, data)

dp.message.middleware(UserMiddleware())

# ============ Commands ============
@dp.message(Command("start"))
async def cmd_start(msg: Message):
    user = await db.get_user(msg.from_user.id)
    used = user["used"]
    quota = user["quota"] or config.default_quota
    pct = (used / quota * 100) if quota else 0
    bar_len = 20
    filled = int(bar_len * pct / 100)
    bar = "█" * filled + "░" * (bar_len - filled)

    await msg.answer(
        "📁 <b>بوت التخزين</b>\n\n"
        "صيفط أي ملف (Document/فيديو/صورة/صوت) وسأخزنو.\n"
        "ملفات zip كتتفك أوتوماتيكياً.\n\n"
        f"📊 <code>{bar}</code> {pct:.1f}%\n"
        f"💾 <code>{human_size(used)} / {human_size(quota)}</code>\n\n"
        "<b>الأوامر:</b>\n"
        "/get [كود] — تحميل\n"
        "/list [صفحة] — ملفاتك\n"
        "/search [نص] — بحث\n"
        "/delete [كود] — حذف\n"
        "/stats — إحصائياتك\n"
        "/help — مساعدة"
    )

@dp.message(Command("help"))
async def cmd_help(msg: Message):
    await msg.answer(
        "📖 <b>المساعدة</b>\n\n"
        "📤 <b>الرفع:</b> Paperclip → File\n"
        "📥 <b>التحميل:</b> <code>/get الكود</code>\n"
        "🔍 <b>البحث:</b> <code>/search اسم</code>\n"
        "🗑 <b>الحذف:</b> <code>/delete الكود</code>\n\n"
        "📦 ملفات zip كتتفك أوتوماتيكياً.\n"
        f"⚠️ الحد الأقصى: {human_size(config.max_file_size)}\n"
        f"🚫 ممنوع: {', '.join(sorted(BLOCKED_EXT))}"
    )

@dp.message(Command("stats"))
async def cmd_stats(msg: Message):
    user = await db.get_user(msg.from_user.id)
    used = user["used"]
    quota = user["quota"] or config.default_quota

    st = os.statvfs(config.storage_dir)
    disk_free = st.f_bavail * st.f_frsize
    disk_total = st.f_blocks * st.f_frsize

    await msg.answer(
        "📊 <b>إحصائياتك</b>\n\n"
        f"💾 استعملت: <code>{human_size(used)}</code>\n"
        f"📦 الحصة: <code>{human_size(quota)}</code>\n"
        f"🆓 باقي: <code>{human_size(max(0, quota - used))}</code>\n\n"
        f"🖥 <b>القرص الكلي:</b>\n"
        f"   مستعمل: <code>{human_size(disk_total - disk_free)}</code>\n"
        f"   فارغ:   <code>{human_size(disk_free)}</code>\n"
        f"   الكل:   <code>{human_size(disk_total)}</code>"
    )

@dp.message(Command("list"))
async def cmd_list(msg: Message, command: CommandObject):
    page = 1
    if command.args:
        try:
            page = max(1, int(command.args.split()[0]))
        except ValueError:
            pass
    per_page = 15
    files = await db.get_user_files(
        msg.from_user.id, limit=per_page + 1, offset=(page - 1) * per_page
    )
    if not files:
        return await msg.answer("📭 ما عندك حتى ملف.")

    has_next = len(files) > per_page
    files = files[:per_page]

    lines = [f"📂 <b>ملفاتك — صفحة {page}</b>\n"]
    for f in files:
        ext = f["filename"].rsplit(".", 1)[-1].lower() if "." in f["filename"] else ""
        icon = {"zip": "📦", "py": "🐍", "txt": "📄", "pdf": "📕",
                "jpg": "🖼", "png": "🖼", "mp4": "🎬", "mp3": "🎵"}.get(ext, "📎")
        lines.append(
            f"{icon} <code>{f['id']}</code> — {f['filename']}\n"
            f"   └ {human_size(f['size'])}"
        )

    buttons = []
    if page > 1:
        buttons.append(InlineKeyboardButton(text="◀️", callback_data=f"list:{page-1}"))
    if has_next:
        buttons.append(InlineKeyboardButton(text="▶️", callback_data=f"list:{page+1}"))
    kb = InlineKeyboardMarkup(inline_keyboard=[buttons]) if buttons else None

    await msg.answer("\n".join(lines), reply_markup=kb)

@dp.callback_query(F.data.startswith("list:"))
async def cb_list(cb: CallbackQuery):
    page = int(cb.data.split(":")[1])
    per_page = 15
    files = await db.get_user_files(
        cb.from_user.id, limit=per_page + 1, offset=(page - 1) * per_page
    )
    if not files:
        await cb.answer("📭 ما كاين ملفات.")
        return

    has_next = len(files) > per_page
    files = files[:per_page]

    lines = [f"📂 <b>ملفاتك — صفحة {page}</b>\n"]
    for f in files:
        lines.append(f"📎 <code>{f['id']}</code> — {f['filename']} ({human_size(f['size'])})")

    buttons = []
    if page > 1:
        buttons.append(InlineKeyboardButton(text="◀️", callback_data=f"list:{page-1}"))
    if has_next:
        buttons.append(InlineKeyboardButton(text="▶️", callback_data=f"list:{page+1}"))
    kb = InlineKeyboardMarkup(inline_keyboard=[buttons]) if buttons else None

    try:
        await cb.message.edit_text("\n".join(lines), reply_markup=kb)
    except TelegramBadRequest:
        pass
    await cb.answer()

@dp.message(Command("search"))
async def cmd_search(msg: Message, command: CommandObject):
    if not command.args:
        return await msg.answer("❌ <code>/search اسم_الملف</code>")
    results = await db.search(msg.from_user.id, command.args.strip())
    if not results:
        return await msg.answer(f"🔍 ما لقيتش: <code>{command.args}</code>")
    lines = [f"🔍 <b>نتائج ({len(results)}):</b>\n"]
    for f in results:
        lines.append(f"📎 <code>{f['id']}</code> — {f['filename']} ({human_size(f['size'])})")
    await msg.answer("\n".join(lines))

@dp.message(Command("get"))
async def cmd_get(msg: Message, command: CommandObject):
    if not command.args:
        return await msg.answer("❌ <code>/get الكود</code>")
    info = await db.get_file(command.args.strip())
    if not info:
        return await msg.answer("❌ ما لقيتوش.")
    if info["user_id"] != msg.from_user.id and msg.from_user.id not in config.admin_ids:
        return await msg.answer("🚫 ماشي ديالك.")

    path = Path(info["path"])
    if not path.exists():
        return await msg.answer("⚠️ الملف تلف ولا تحيد.")

    status = await msg.answer("⏳ كنصيفط...")
    try:
        await msg.answer_document(FSInputFile(path, filename=info["filename"]))
        await status.delete()
    except Exception as e:
        log.exception("get failed")
        await status.edit_text(f"❌ خطأ: <code>{str(e)[:200]}</code>")

@dp.message(Command("delete"))
async def cmd_delete(msg: Message, command: CommandObject):
    if not command.args:
        return await msg.answer("❌ <code>/delete الكود</code>")
    info = await db.get_file(command.args.strip())
    if not info:
        return await msg.answer("❌ ما لقيتوش.")
    if info["user_id"] != msg.from_user.id and msg.from_user.id not in config.admin_ids:
        return await msg.answer("🚫 ماشي ديالك.")

    try:
        Path(info["path"]).unlink(missing_ok=True)
    except Exception:
        pass
    await db.delete_file(info["id"])
    await msg.answer(f"🗑 تحيد: <code>{info['id']}</code>")

# ============ Admin ============
@dp.message(Command("admin"))
async def cmd_admin(msg: Message):
    if msg.from_user.id not in config.admin_ids:
        return
    s = await db.get_stats()
    st = os.statvfs(config.storage_dir)
    free = st.f_bavail * st.f_frsize
    total = st.f_blocks * st.f_frsize

    await msg.answer(
        "👑 <b>لوحة الإدارة</b>\n\n"
        f"📦 ملفات: <code>{s['files']}</code>\n"
        f"👥 مستخدمين: <code>{s['users']}</code>\n"
        f"💾 حجم: <code>{human_size(s['bytes'])}</code>\n"
        f"🖥 قرص: <code>{human_size(total - free)} / {human_size(total)}</code>\n\n"
        "/setquota [uid] [GB]\n"
        "/ban [uid] | /unban [uid]\n"
        "/cleanup [أيام]"
    )

@dp.message(Command("setquota"))
async def cmd_setquota(msg: Message, command: CommandObject):
    if msg.from_user.id not in config.admin_ids:
        return
    try:
        uid, gb = command.args.split()
        await db.set_quota(int(uid), int(gb) * 1024**3)
        await msg.answer(f"✅ حصة {uid} = {gb} GB")
    except Exception:
        await msg.answer("❌ <code>/setquota uid GB</code>")

@dp.message(Command("ban"))
async def cmd_ban(msg: Message, command: CommandObject):
    if msg.from_user.id not in config.admin_ids:
        return
    try:
        await db.ban_user(int(command.args), True)
        await msg.answer(f"🚫 حظرت {command.args}")
    except Exception:
        await msg.answer("❌ <code>/ban uid</code>")

@dp.message(Command("unban"))
async def cmd_unban(msg: Message, command: CommandObject):
    if msg.from_user.id not in config.admin_ids:
        return
    try:
        await db.ban_user(int(command.args), False)
        await msg.answer(f"✅ رفعت الحظر على {command.args}")
    except Exception:
        await msg.answer("❌ <code>/unban uid</code>")

@dp.message(Command("cleanup"))
async def cmd_cleanup(msg: Message, command: CommandObject):
    if msg.from_user.id not in config.admin_ids:
        return
    try:
        days = int(command.args)
    except Exception:
        return await msg.answer("❌ <code>/cleanup أيام</code>")
    status = await msg.answer("🧹 كننظف...")
    count, size = await db.cleanup_old(days)
    await status.edit_text(f"✅ تحيدو {count} ملف ({human_size(size)})")

# ============ File upload ============
async def handle_upload(msg: Message, file_id: str, filename: str, file_size: int):
    if is_blocked(filename):
        return await msg.answer(f"🚫 نوع الملف ممنوع: <code>{Path(filename).suffix}</code>")

    if not await db.rate_check(msg.from_user.id, config.rate_limit_per_min):
        return await msg.answer("⏳ بطّأ شوية، جرب بعد دقيقة.")

    if file_size > config.max_file_size:
        return await msg.answer(
            f"❌ الملف كبير: {human_size(file_size)}\n"
            f"الحد: {human_size(config.max_file_size)}"
        )

    ok, used, quota = await db.check_quota(
        msg.from_user.id, file_size, config.default_quota
    )
    if not ok:
        return await msg.answer(
            f"❌ تجاوزت الحصة!\n"
            f"استعملت: {human_size(used)}\n"
            f"الحصة: {human_size(quota)}"
        )

    filename = sanitize(filename)
    status = await msg.answer("⏳ كنحمل...")

    try:
        tg_file = await bot.get_file(file_id)
        fid = storage.generate_id(msg.from_user.id, filename, datetime.utcnow().isoformat())
        dest = config.storage_dir / f"{fid}_{filename}"

        stream = await bot.download_file(tg_file.file_path)
        file_hash, total = await storage.save_stream(stream, dest)

        # dedup
        existing = await db.find_by_hash(file_hash, msg.from_user.id)
        if existing:
            dest.unlink(missing_ok=True)
            await status.edit_text(
                f"♻️ <b>الملف موجود من قبل!</b>\n\n"
                f"🆔 <code>{existing['id']}</code>\n"
                f"📄 {existing['filename']}\n"
                f"📦 {human_size(existing['size'])}"
            )
            return

        await db.add_file(
            fid, msg.from_user.id, filename, total,
            file_hash, file_id, str(dest),
        )
        log.info("Uploaded: %s (%s) by %s", fid, human_size(total), msg.from_user.id)

        await status.edit_text(
            f"✅ <b>تخزن!</b>\n\n"
            f"🆔 <code>{fid}</code>\n"
            f"📄 {filename}\n"
            f"📦 {human_size(total)}\n\n"
            f"<code>/get {fid}</code>"
        )
    except Exception as e:
        log.exception("upload failed")
        try:
            await status.edit_text(f"❌ خطأ: <code>{str(e)[:200]}</code>")
        except Exception:
            pass

@dp.message(F.document)
async def on_document(msg: Message):
    doc = msg.document
    name = sanitize(doc.file_name or f"file_{doc.file_id[:8]}")
    if name.lower().endswith(".zip"):
        await handle_zip(msg, doc.file_id, name, doc.file_size or 0)
    else:
        await handle_upload(msg, doc.file_id, name, doc.file_size or 0)

async def handle_zip(msg: Message, file_id: str, filename: str, file_size: int):
    if not await db.rate_check(msg.from_user.id, config.rate_limit_per_min):
        return await msg.answer("⏳ بطّأ شوية.")
    if file_size > config.max_file_size:
        return await msg.answer(f"❌ الـ zip كبير: {human_size(file_size)}")

    status = await msg.answer("📦 كنحمل الـ zip...")
    try:
        tg_file = await bot.get_file(file_id)
        fid = storage.generate_id(msg.from_user.id, filename, datetime.utcnow().isoformat())
        zip_path = config.storage_dir / f"zip_{fid}.zip"

        stream = await bot.download_file(tg_file.file_path)
        _, total = await storage.save_stream(stream, zip_path)

        await status.edit_text("📦 كنفك الـ zip...")
        extract_dir = config.storage_dir / f"zip_{fid}"

        try:
            extracted = await storage.extract_zip(zip_path, extract_dir)
        except Exception as e:
            zip_path.unlink(missing_ok=True)
            return await status.edit_text(f"❌ فك الـ zip فشل: <code>{e}</code>")

        if not extracted:
            zip_path.unlink(missing_ok=True)
            return await status.edit_text("❌ الـ zip فارغ.")

        codes = []
        total_added = 0
        skipped = 0

        for p in extracted:
            if not p.is_file():
                continue
            rel = str(p.relative_to(extract_dir))
            if is_blocked(rel):
                p.unlink(missing_ok=True)
                skipped += 1
                continue
            child_size = p.stat().st_size
            ok, _, _ = await db.check_quota(
                msg.from_user.id, child_size, config.default_quota
            )
            if not ok:
                p.unlink(missing_ok=True)
                skipped += 1
                continue

            child_fid = storage.generate_id(msg.from_user.id, rel, fid)
            await db.add_file(
                child_fid, msg.from_user.id, rel, child_size,
                None, None, str(p), source="zip", parent_zip=fid,
            )
            total_added += child_size
            codes.append(f"<code>{child_fid}</code> — {rel}")

        zip_path.unlink(missing_ok=True)
        try:
            extract_dir.rmdir()
        except OSError:
            pass

        preview = "\n".join(codes[:20])
        more = f"\n... و {len(codes) - 20} ملف آخر" if len(codes) > 20 else ""
        skip_msg = f"\n⚠️ {skipped} ملف تخطى (حجم/نوع)" if skipped else ""

        await status.edit_text(
            f"✅ <b>تفك الـ zip!</b>\n\n"
            f"📦 {len(codes)} ملف — {human_size(total_added)}{skip_msg}\n\n"
            f"{preview}{more}\n\n"
            "<code>/get الكود</code>"
        )
    except Exception as e:
        log.exception("zip failed")
        try:
            await status.edit_text(f"❌ خطأ: <code>{str(e)[:200]}</code>")
        except Exception:
            pass

@dp.message(F.video | F.audio | F.voice | F.photo)
async def on_media(msg: Message):
    if msg.video:
        fid, name, size = msg.video.file_id, msg.video.file_name or "video.mp4", msg.video.file_size or 0
    elif msg.audio:
        fid, name, size = msg.audio.file_id, msg.audio.file_name or "audio.mp3", msg.audio.file_size or 0
    elif msg.voice:
        fid, name, size = msg.voice.file_id, "voice.ogg", msg.voice.file_size or 0
    else:
        photo = msg.photo[-1]
        fid, name, size = photo.file_id, "photo.jpg", photo.file_size or 0
    await handle_upload(msg, fid, name, size)

# ============ Fallback ============
@dp.message(F.text & ~F.text.startswith("/"))
async def on_text(msg: Message):
    await msg.answer("📎 صيفط الملف كـ Document باش نخزنو.\n/help للمساعدة.")

# ============ Main ============
async def main():
    await db.init()
    log.info("✅ DB ready: %s", config.db_path)
    log.info("📁 Storage: %s", config.storage_dir)
    log.info("👑 Admins: %s", config.admin_ids)
    log.info("🚀 Starting polling...")
    try:
        await dp.start_polling(bot)
    finally:
        await db.close()
        await bot.session.close()
        log.info("👋 Stopped")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Interrupted")
