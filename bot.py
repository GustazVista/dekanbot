import asyncio, http.server, os, threading
from collections import Counter

import httpx
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M, Update, WebAppInfo
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

TOKEN = os.environ["BOT_TOKEN"]
FORM = os.environ["FORM_URL"]
API = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/"
KEY = os.environ["SUPABASE_SERVICE_KEY"]
sb = httpx.AsyncClient(headers={"apikey": KEY, "Authorization": f"Bearer {KEY}", "Prefer": "return=minimal"}, timeout=10)

WELCOME = "Assalomu alaykum! Dekanga murojaat botiga xush kelibsiz. Tanlang:"
ABOUT = ("Bu bot orqali dekanga shikoyat, taklif yoki murojaatingizni yuborishingiz mumkin.\n\n"
         "Anonim murojaatda ismingiz va telefoningiz so'ralmaydi, dekanat yuboruvchini ko'rmaydi. "
         "Holatni kuzatish uchun murojaat Telegram hisobingiz bilan yashirin bog'lanadi.")
STEPS = ["name", "faculty", "group_no", "phone", "message"]
PROFILE = STEPS[:4]
ASK = {"name": "Ism familiyangizni yozing:", "faculty": "Fakultetingizni yozing:",
       "group_no": "Guruh raqamingizni yozing:", "phone": "Telefon raqamingizni yozing:",
       "message": "Murojaatingizni yozing:"}
LIMIT = {"name": 100, "faculty": 100, "group_no": 30, "phone": 30, "message": 3000}

MENU = M([[B("📝 Murojaat yuborish", callback_data="send")],
          [B("🌐 Veb-forma", web_app=WebAppInfo(FORM))],
          [B("👤 Ma'lumotlar", callback_data="info"), B("ℹ️ Bot haqida", callback_data="about")]])
SUB = M([[B("📋 Ma'lumot bilan", callback_data="full"), B("🕶 Anonim", callback_data="anon")],
         [B("⬅️ Orqaga", callback_data="menu")]])
CANCEL = M([[B("⬅️ Bekor qilish", callback_data="menu")]])
EDIT = M([[B("✏️ O'zgartirish", callback_data="edit")], [B("⬅️ Orqaga", callback_data="menu")]])


async def db(method, table, **kw):
    r = await sb.request(method, API + table, **kw)
    r.raise_for_status()
    return r.json() if method == "GET" else None


async def profile(uid):
    rows = await db("GET", "tg_users", params={"tg_id": f"eq.{uid}", "select": "name,faculty,group_no,phone"})
    return rows[0] if rows else None


async def info(uid):
    try:
        rows = await db("GET", "murojaatlar", params={"tg_id": f"eq.{uid}", "select": "type,status"})
        p = await profile(uid) or {}
    except httpx.HTTPError:
        return "Xatolik. Keyinroq urinib ko'ring."
    n, s = Counter(r["type"] for r in rows), Counter(r["status"] for r in rows)
    return (f"👤 Ma'lumotlaringiz\nIsm: {p.get('name', '—')}\nFakultet: {p.get('faculty', '—')}\n"
            f"Guruh: {p.get('group_no', '—')}\nTelefon: {p.get('phone', '—')}\n\n"
            f"📨 Murojaatlar: {len(rows)} (anonim: {n['anonim']}, ma'lumot bilan: {n['full']})\n"
            f"🆕 Yangi: {s['yangi']}\n🟡 Ko'rib chiqilmoqda: {s['korilmoqda']}\n🟢 Ko'rib chiqildi: {s['korildi']}")


async def menu(u: Update, c: ContextTypes.DEFAULT_TYPE):
    c.user_data.pop("flow", None)
    await u.message.reply_text(WELCOME, reply_markup=MENU)


async def button(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q = u.callback_query
    await q.answer()
    d, kb = q.data, MENU
    if d == "send":
        text, kb = "Murojaat turini tanlang:", SUB
    elif d in ("full", "anon", "edit"):
        steps, data, note = {"full": STEPS, "anon": ["message"], "edit": PROFILE}[d], {}, ""
        if d == "full":
            try:
                p = await profile(q.from_user.id)
            except httpx.HTTPError:
                p = None
            if p:
                steps, data, note = ["message"], p, "Saqlangan ma'lumotlaringiz ishlatiladi.\n"
        c.user_data["flow"] = {"type": {"full": "full", "anon": "anonim", "edit": "edit"}[d],
                               "steps": steps, "data": data, "i": 0}
        text, kb = note + ASK[steps[0]], CANCEL
    elif d == "info":
        text, kb = await info(q.from_user.id), EDIT
    elif d == "about":
        text = ABOUT
    else:
        c.user_data.pop("flow", None)
        text = WELCOME
    try:
        await q.edit_message_text(text, reply_markup=kb)
    except BadRequest:
        pass


async def text(u: Update, c: ContextTypes.DEFAULT_TYPE):
    f = c.user_data.get("flow")
    if not f:
        return await menu(u, c)
    step = f["steps"][f["i"]]
    t = u.message.text.strip()
    if not t or len(t) > LIMIT[step]:
        return await u.message.reply_text(f"Bo'sh yoki juda uzun (eng ko'pi {LIMIT[step]} belgi). Qayta yozing:")
    f["data"][step] = t
    f["i"] += 1
    if f["i"] < len(f["steps"]):
        return await u.message.reply_text(ASK[f["steps"][f["i"]]], reply_markup=CANCEL)
    uid = u.effective_user.id
    try:
        if "name" in f["steps"]:
            await db("POST", "tg_users", params={"on_conflict": "tg_id"},
                     headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                     json={"tg_id": uid, **{k: f["data"][k] for k in PROFILE}})
        if f["type"] != "edit":
            await db("POST", "murojaatlar", json={"type": f["type"], "tg_id": uid, **f["data"]})
    except httpx.HTTPError:
        f["i"] -= 1
        f["data"].pop(f["steps"][f["i"]])
        return await u.message.reply_text("Xatolik. Oxirgi javobingizni qayta yuboring:")
    c.user_data.pop("flow")
    await u.message.reply_text(
        "Ma'lumotlaringiz saqlandi." if f["type"] == "edit" else "Murojaatingiz yuborildi.", reply_markup=MENU)


async def outbox(app):
    while True:
        try:
            for o in await db("GET", "outbox", params={
                    "sent": "eq.false", "order": "id", "limit": "20", "select": "id,text,murojaatlar(tg_id)"}):
                tg = (o["murojaatlar"] or {}).get("tg_id")
                if tg:
                    try:
                        await app.bot.send_message(tg, f"✉️ Dekanatdan xabar:\n\n{o['text']}")
                    except Exception:
                        pass
                await db("PATCH", "outbox", params={"id": f"eq.{o['id']}"}, json={"sent": True})
        except Exception as e:
            print("outbox error:", e)
        await asyncio.sleep(15)


async def start_outbox(app):
    app.create_task(outbox(app))


class Ping(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    server = http.server.HTTPServer(("", int(os.environ.get("PORT", 10000))), Ping)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app = Application.builder().token(TOKEN).post_init(start_outbox).build()
    app.add_handler(MessageHandler(filters.COMMAND, menu))
    app.add_handler(CallbackQueryHandler(button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text))
    app.run_polling(drop_pending_updates=True)
