import asyncio
import html
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

# ======== التوكن والأدمن (جاهزين) ========
BOT_TOKEN = "9240937659:AAFnFyHy6SkKYpc_tWFWT3XCNDD6lcn6Btw"
ADMIN_IDS = [8781171465]
# ==========================================

WORK_DIR = Path("hosted_bots").resolve()
WORK_DIR.mkdir(parents=True, exist_ok=True)

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher()

PROCS: dict[str, dict] = {}

def is_admin(msg: Message) -> bool:
    return msg.from_user and msg.from_user.id in ADMIN_IDS

def clean_name(name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", name.strip())
    return name[:35] or "bot"

def find_main(project: Path) -> str | None:
    for cand in ("main.py", "bot.py", "app.py", "run.py"):
        if (project / cand).is_file():
            return cand
    for p in project.rglob("*.py"):
        if p.name != "__init__.py" and ".venv" not in str(p):
            return str(p.relative_to(project))
    return None

def safe_extract(zip_path: Path, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if ".." in name or name.startswith("/"):
                continue
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest.resolve())):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)

def flatten_if_single_dir(project: Path):
    items = [p for p in project.iterdir() if p.name != "__MACOSX"]
    if len(items) == 1 and items[0].is_dir():
        inner = items[0]
        for child in inner.iterdir():
            shutil.move(str(child), str(project / child.name))
        inner.rmdir()

def load_env_file(project: Path) -> dict:
    env_extra = {}
    dotenv = project / ".env"
    if dotenv.is_file():
        for line in dotenv.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env_extra[k.strip()] = v.strip().strip('"').strip("'")
    return env_extra

async def install_reqs(project: Path, status: Message) -> bool:
    req = project / "requirements.txt"
    if not req.is_file():
        return True
    await status.edit_text("📦 كنثبت المكتبات (`requirements.txt`)...")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pip", "install", "--no-cache-dir", "-r", str(req),
        cwd=str(project),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await proc.communicate()
    if proc.returncode != 0:
        tail = html.escape(out.decode(errors="ignore")[-1200:])
        await status.edit_text(f"❌ فشل تثبيت المكتبات:\n<pre>{tail}</pre>")
        return False
    return True

async def start_bot(name: str) -> tuple[bool, str]:
    project = WORK_DIR / name
    if not project.is_dir():
        return False, "❌ البوت ما موجودش."

    info = PROCS.get(name)
    if info and info.get("proc") and info["proc"].returncode is None:
        return False, "⚠️ البوت خدام من قبل."

    main_file = (info or {}).get("main") or find_main(project)
    if not main_file or not (project / main_file).is_file():
        return False, f"❌ ما لقيتش ملف رئيسي. استعمل:\n<code>/setmain {name} main.py</code>"

    env = os.environ.copy()
    env.update(load_env_file(project))

    log_path = project / "bot.log"
    log_file = open(log_path, "ab")

    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-u", main_file,
        cwd=str(project),
        stdout=log_file,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
    )
    log_file.close()

    PROCS[name] = {"proc": proc, "main": main_file}
    (project / ".meta.json").write_text(
        json.dumps({"main": main_file, "auto": True}), encoding="utf-8"
    )

    await asyncio.sleep(1.5)
    if proc.returncode is not None:
        return False, f"❌ طاح فوراً (كود {proc.returncode}). شوف:\n<code>/logs {name}</code>"

    return True, f"🚀 تشغل <code>{name}</code> (PID {proc.pid})"

async def stop_proc(name: str) -> bool:
    info = PROCS.get(name)
    if not info or not info.get("proc") or info["proc"].returncode is not None:
        return False
    info["proc"].terminate()
    try:
        await asyncio.wait_for(info["proc"].wait(), timeout=5)
    except asyncio.TimeoutError:
        info["proc"].kill()
    info["proc"] = None
    return True

# ================= الأوامر =================

@dp.message(Command("start", "help"))
async def cmd_start(msg: Message):
    if not is_admin(msg):
        return await msg.answer("🚫 هاد البوت خاص بالأدمن فقط.")
    await msg.answer(
        "🖥 <b>مدير استضافة البوتات</b>\n\n"
        "1️⃣ صيفط البوت ديالك كملف <b>.zip</b> (فيه مثلاً <code>main.py</code> + <code>requirements.txt</code> + <code>.env</code> إلا كان).\n"
        "2️⃣ البوت كيفك الملف، يثبت المكتبات، ويوجد البوت.\n"
        "3️⃣ تشغلو بـ <code>/run الاسم</code>.\n\n"
        "<b>الأوامر:</b>\n"
        "/list — لائحة البوتات\n"
        "/run الاسم — تشغيل\n"
        "/stop الاسم — إيقاف\n"
        "/restart الاسم — إعادة تشغيل\n"
        "/logs الاسم — اللوغات\n"
        "/setmain الاسم main.py — تحديد الملف الرئيسي\n"
        "/delete الاسم — حذف"
    )

@dp.message(Command("list"))
async def cmd_list(msg: Message):
    if not is_admin(msg):
        return
    dirs = sorted([p for p in WORK_DIR.iterdir() if p.is_dir()])
    if not dirs:
        return await msg.answer("📭 ما كاين حتى بوت. صيفط ملف <code>.zip</code>.")

    lines = ["📂 <b>البوتات:</b>\n"]
    for d in dirs:
        info = PROCS.get(d.name, {})
        proc = info.get("proc")
        running = proc is not None and proc.returncode is None
        state = "🟢 خدام" if running else "🔴 واقف"
        main = info.get("main") or find_main(d) or "?"
        lines.append(f"• <code>{d.name}</code> — {state} (<code>{html.escape(main)}</code>)")
    await msg.answer("\n".join(lines))

@dp.message(Command("run"))
async def cmd_run(msg: Message, command: CommandObject):
    if not is_admin(msg) or not command.args:
        return await msg.answer("❌ <code>/run الاسم</code>")
    name = clean_name(command.args)
    ok, text = await start_bot(name)
    await msg.answer(text)

@dp.message(Command("stop"))
async def cmd_stop(msg: Message, command: CommandObject):
    if not is_admin(msg) or not command.args:
        return await msg.answer("❌ <code>/stop الاسم</code>")
    name = clean_name(command.args)
    if await stop_proc(name):
        await msg.answer(f"🛑 وقفت <code>{name}</code>")
    else:
        await msg.answer("⚠️ البوت واقف أصلاً.")

@dp.message(Command("restart"))
async def cmd_restart(msg: Message, command: CommandObject):
    if not is_admin(msg) or not command.args:
        return await msg.answer("❌ <code>/restart الاسم</code>")
    name = clean_name(command.args)
    await stop_proc(name)
    ok, text = await start_bot(name)
    await msg.answer(text)

@dp.message(Command("logs"))
async def cmd_logs(msg: Message, command: CommandObject):
    if not is_admin(msg) or not command.args:
        return await msg.answer("❌ <code>/logs الاسم</code>")
    name = clean_name(command.args)
    log_path = WORK_DIR / name / "bot.log"
    if not log_path.is_file():
        return await msg.answer("📭 ما كاين حتى لوغ.")
    text = log_path.read_text(encoding="utf-8", errors="ignore")[-3000:]
    if not text.strip():
        text = "فارغ"
    await msg.answer(f"📜 <b>لوغات {name}:</b>\n<pre>{html.escape(text)}</pre>")

@dp.message(Command("setmain"))
async def cmd_setmain(msg: Message, command: CommandObject):
    if not is_admin(msg) or not command.args:
        return await msg.answer("❌ <code>/setmain الاسم main.py</code>")
    parts = command.args.split(maxsplit=1)
    if len(parts) < 2:
        return await msg.answer("❌ <code>/setmain الاسم main.py</code>")
    name = clean_name(parts[0])
    main_file = parts[1].strip()
    project = WORK_DIR / name
    if not (project / main_file).is_file():
        return await msg.answer("❌ الملف ما كاينش داخل مجلد البوت.")
    PROCS.setdefault(name, {})["main"] = main_file
    (project / ".meta.json").write_text(
        json.dumps({"main": main_file, "auto": True}), encoding="utf-8"
    )
    await msg.answer(f"✅ الملف الرئيسي ولى <code>{html.escape(main_file)}</code>")

@dp.message(Command("delete"))
async def cmd_delete(msg: Message, command: CommandObject):
    if not is_admin(msg) or not command.args:
        return await msg.answer("❌ <code>/delete الاسم</code>")
    name = clean_name(command.args)
    await stop_proc(name)
    PROCS.pop(name, None)
    project = WORK_DIR / name
    if project.is_dir():
        shutil.rmtree(project, ignore_errors=True)
    await msg.answer(f"🗑 تمسح <code>{name}</code>")

# ================= استقبال البوتات =================

@dp.message(F.document)
async def on_document(msg: Message):
    if not is_admin(msg):
        return await msg.answer("🚫 غير الأدمن.")

    doc = msg.document
    filename = doc.file_name or "bot.zip"
    if not (filename.endswith(".zip") or filename.endswith(".py") or filename.endswith(".txt")):
        return await msg.answer("❌ صيفط البوت كملف <code>.zip</code> (أو <code>.py</code>).")

    status = await msg.answer("⏳ كنحمل الملف...")
    try:
        tg_file = await bot.get_file(doc.file_id)
        raw = await bot.download_file(tg_file.file_path)
        data = raw.getvalue()

        base_name = clean_name(Path(filename).stem)
        project = WORK_DIR / base_name
        project.mkdir(parents=True, exist_ok=True)

        if filename.endswith(".zip"):
            zip_path = project / "upload.zip"
            zip_path.write_bytes(data)
            await status.edit_text("📦 كنفك الـ zip...")
            safe_extract(zip_path, project)
            zip_path.unlink(missing_ok=True)
            flatten_if_single_dir(project)
        else:
            (project / filename).write_bytes(data)

        if not await install_reqs(project, status):
            return

        main_file = find_main(project)
        if main_file:
            PROCS.setdefault(base_name, {})["main"] = main_file
            (project / ".meta.json").write_text(
                json.dumps({"main": main_file, "auto": True}), encoding="utf-8"
            )

        await status.edit_text(
            f"✅ <b>ترفع البوت!</b>\n\n"
            f"📛 الاسم: <code>{base_name}</code>\n"
            f"📄 الملف الرئيسي: <code>{html.escape(main_file or 'ما لقيتش')}</code>\n\n"
            f"شغلو: <code>/run {base_name}</code>\n"
            f"إلا بغيتي تبدل الملف الرئيسي: <code>/setmain {base_name} main.py</code>"
        )
    except Exception as e:
        await status.edit_text(f"❌ خطأ: <code>{html.escape(str(e)[:300])}</code>")

@dp.message(F.text & ~F.text.startswith("/"))
async def on_text(msg: Message):
    if is_admin(msg):
        await msg.answer("📎 صيفط البوت ديالك كملف <b>.zip</b> باش نستضيفو.")

# ================= التشغيل =================

async def auto_start_all():
    for d in WORK_DIR.iterdir():
        if not d.is_dir():
            continue
        meta_p = d / ".meta.json"
        if meta_p.is_file():
            try:
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                if meta.get("auto") and (d / meta.get("main", "")).is_file():
                    PROCS.setdefault(d.name, {})["main"] = meta["main"]
                    await start_bot(d.name)
            except Exception:
                pass

async def main():
    print("🚀 Bot Hosting Manager started", flush=True)
    await auto_start_all()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
