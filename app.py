import os
import asyncio
import logging
import io
import psycopg2
from aiohttp import web, ClientSession
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiogram.types import BufferedInputFile
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import User
from telethon.tl.functions.channels import GetParticipantsRequest
from telethon.tl.types import ChannelParticipantsAdmins

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
LZT_TOKEN = os.getenv("LZT_TOKEN", "")

WEBHOOK_HOST = os.getenv("RENDER_EXTERNAL_URL", "https://твой-сайт.onrender.com")
WEBHOOK_PATH = "/webhook"
WEBHOOK_URL = f"{WEBHOOK_HOST}{WEBHOOK_PATH}"

LOGO_URL = "https://raw.githubusercontent.com/sava26181-glitch/Foort-/main/IMG_8184.jpeg"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

SESSIONS_DIR = "sessions"
os.makedirs(SESSIONS_DIR, exist_ok=True)

accounts = {}
parsed_users = set()
main_client = None
main_phone = None
main_code_hash = None
LOGO_BYTES = None

LZT_API = "https://api.lzt.market"

class States(StatesGroup):
    waiting_main_phone = State()
    waiting_main_code = State()
    waiting_main_password = State()
    waiting_chat_link = State()
    waiting_limit = State()
    waiting_spam_text = State()
    waiting_lzt_category = State()
    waiting_lzt_price = State()
    waiting_lzt_count = State()

# --- БД ---
def get_db():
    return psycopg2.connect(DATABASE_URL, connect_timeout=5)

def init_db():
    if not DATABASE_URL: return
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                account_name TEXT PRIMARY KEY,
                session_string TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"[DB] Ошибка: {e}")

def db_save_session(account_name, session_string):
    if not DATABASE_URL: return
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO sessions (account_name, session_string) 
            VALUES (%s, %s)
            ON CONFLICT (account_name) DO UPDATE SET session_string = EXCLUDED.session_string
        """, (account_name, session_string))
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"[DB] Ошибка сохранения: {e}")

def db_load_sessions():
    if not DATABASE_URL: return []
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT account_name, session_string FROM sessions")
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return rows
    except:
        return []

# --- ЛОГО ---
async def download_logo():
    global LOGO_BYTES
    async with ClientSession() as session:
        try:
            async with session.get(LOGO_URL) as resp:
                if resp.status == 200:
                    LOGO_BYTES = await resp.read()
        except: pass

async def send_menu(chat_id, text, reply_markup=None, message_to_delete=None):
    if message_to_delete:
        try: await message_to_delete.delete()
        except: pass
    if LOGO_BYTES:
        try:
            return await bot.send_photo(chat_id, BufferedInputFile(LOGO_BYTES, "logo.jpg"), caption=text, reply_markup=reply_markup, parse_mode="HTML")
        except: pass
    return await bot.send_message(chat_id, text, reply_markup=reply_markup, parse_mode="HTML")

async def load_account(name, sess_str):
    client = TelegramClient(StringSession(sess_str), API_ID, API_HASH)
    await client.connect()
    if await client.is_user_authorized():
        accounts[name] = client
        return client
    await client.disconnect()
    return None

def main_menu():
    b = InlineKeyboardBuilder()
    b.button(text="Получить сессию (main)", callback_data="get_main_session", style="primary")
    b.button(text="Список аккаунтов", callback_data="list_acc", style="primary")
    b.button(text="Список юзеров", callback_data="list_users", style="primary")
    b.button(text="Парсер чата", callback_data="start_parser", style="primary")
    b.button(text="Рассылка", callback_data="start_spam", style="primary")
    b.button(text="Спамблок", callback_data="check_spam", style="primary")
    b.button(text="Купить LZT", callback_data="lzt_buy", style="primary")
    b.adjust(1)
    return b.as_markup()

# --- АВТОРИЗАЦИЯ ---
@dp.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    await state.clear()
    global main_client
    if main_client is None:
        main_client = TelegramClient(StringSession(), API_ID, API_HASH)
        try: await main_client.connect()
        except Exception as e: return await message.answer(f"Ошибка: {e}")
    if await main_client.is_user_authorized():
        await send_menu(message.chat.id, "Панель управления:", reply_markup=main_menu(), message_to_delete=message)
    else:
        await message.answer("Введи номер телефона (+7999...):")
        await state.set_state(States.waiting_main_phone)

@dp.message(States.waiting_main_phone)
async def auth_phone(message: types.Message, state: FSMContext):
    global main_phone, main_code_hash, main_client
    main_phone = message.text.strip()
    try:
        if not main_client.is_connected(): await main_client.connect()
        sent = await main_client.send_code_request(main_phone)
        main_code_hash = sent.phone_code_hash
        await message.answer("Код:")
        await state.set_state(States.waiting_main_code)
    except Exception as e:
        await message.answer(f"Ошибка: {e}"); await state.clear()

@dp.message(States.waiting_main_code)
async def auth_code(message: types.Message, state: FSMContext):
    code = message.text.replace(" ", "")
    try:
        await main_client.sign_in(main_phone, code, phone_code_hash=main_code_hash)
        asyncio.create_task(asyncio.to_thread(db_save_session, "main_parser", StringSession.save(main_client.session)))
        await send_menu(message.chat.id, "✅ Авторизован.", reply_markup=main_menu(), message_to_delete=message)
        await state.clear()
    except Exception as e:
        if "password" in str(e).lower() or "Two-step" in str(e):
            await message.answer("Пароль 2FA:")
            await state.set_state(States.waiting_main_password)
        else:
            await message.answer(f"Ошибка: {e}"); await state.clear()

@dp.message(States.waiting_main_password)
async def auth_pass(message: types.Message, state: FSMContext):
    try:
        await main_client.sign_in(password=message.text)
        asyncio.create_task(asyncio.to_thread(db_save_session, "main_parser", StringSession.save(main_client.session)))
        await send_menu(message.chat.id, "✅ Авторизован.", reply_markup=main_menu(), message_to_delete=message)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    await state.clear()

@dp.callback_query(F.data == "get_main_session")
async def get_main_session(callback: types.CallbackQuery):
    if not main_client or not await main_client.is_user_authorized(): return await callback.answer("Не авторизован", show_alert=True)
    s = StringSession.save(main_client.session)
    await callback.message.answer(f"<code>{s}</code>", parse_mode="HTML")
    await callback.answer()

# --- LZT API ---
@dp.callback_query(F.data == "lzt_buy")
async def lzt_buy_start(callback: types.CallbackQuery, state: FSMContext):
    if not LZT_TOKEN: return await callback.message.answer("Нет LZT_TOKEN")
    await callback.message.answer("Категория (напр. telegram):")
    await state.set_state(States.waiting_lzt_category)
    await callback.answer()

@dp.message(States.waiting_lzt_category)
async def lzt_cat(message: types.Message, state: FSMContext):
    await state.update_data(lzt_cat=message.text.strip())
    await message.answer("Макс. цена (руб):")
    await state.set_state(States.waiting_lzt_price)

@dp.message(States.waiting_lzt_price)
async def lzt_price(message: types.Message, state: FSMContext):
    await state.update_data(lzt_price=float(message.text))
    await message.answer("Сколько купить:")
    await state.set_state(States.waiting_lzt_count)

@dp.message(States.waiting_lzt_count)
async def lzt_count(message: types.Message, state: FSMContext):
    count = int(message.text)
    data = await state.get_data()
    cat, price = data['lzt_cat'], data['lzt_price']
    await message.answer(f"⏳ Ищу {count} шт. до {price} ₽...")
    
    headers = {"Authorization": f"Bearer {LZT_TOKEN}", "Accept": "application/json"}
    async with ClientSession() as session:
        # Поиск
        url = f"{LZT_API}/{cat}?pmin=0&pmax={price}&order_by=price_to_up"
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                return await message.answer(f"Ошибка API: {resp.status} {await resp.text()}")
            res = await resp.json()
            items = res.get("items", [])[:count]
            if not items: return await message.answer("Ничего не найдено.")
            
            bought = 0
            for item in items:
                iid = item["item_id"]
                # Покупка
                buy_url = f"{LZT_API}/{iid}/buy"
                async with session.post(buy_url, headers=headers, json={"price": item["price"]}) as b_resp:
                    if b_resp.status != 200:
                        await message.answer(f"Не купил {iid}: {b_resp.status}")
                        continue
                    
                    # Получение сессии (эндпоинт /telegram-session или подобный)
                    # У LZT API для TG это /telegram-session
                    sess_url = f"{LZT_API}/{iid}/telegram-session"
                    async with session.get(sess_url, headers=headers) as s_resp:
                        if s_resp.status == 200:
                            s_data = await s_resp.json()
                            # В ответе обычно {"session": "..."} или просто строка
                            session_str = s_data.get("session") or s_data.get("telegram_session")
                            if session_str:
                                name = f"lzt_{iid}"
                                client = await load_account(name, session_str)
                                if client:
                                    accounts[name] = client
                                    asyncio.create_task(asyncio.to_thread(db_save_session, name, session_str))
                                    bought += 1
                                    await message.answer(f"✅ {name} куплен и добавлен")
                                else:
                                    await message.answer(f"⚠️ {name} сессия не авторизована")
                        else:
                            await message.answer(f"Ошибка получения сессии {iid}")
    await send_menu(message.chat.id, f"Готово. Куплено: {bought}", reply_markup=main_menu())
    await state.clear()

# --- ФАЙЛЫ .SESSION ---
@dp.message(F.document)
async def handle_session(message: types.Message):
    if message.from_user.id != ADMIN_ID: return
    doc = message.document
    if not (doc.file_name.endswith('.session') or doc.file_name.endswith('.txt')): return
    name = doc.file_name.rsplit('.', 1)[0]
    await message.answer(f"⏳ Скачиваю {doc.file_name}...", parse_mode="HTML")
    path = os.path.join(SESSIONS_DIR, doc.file_name)
    await message.download(destination=path)
    try:
        if doc.file_name.endswith('.txt'):
            with open(path) as f: sess_str = f.read().strip()
            client = TelegramClient(StringSession(sess_str), API_ID, API_HASH)
        else:
            from telethon.sessions import SQLiteSession
            sess = SQLiteSession(path)
            dc_ips = {1: ('149.154.175.53', 443), 2: ('149.154.167.51', 443), 3: ('149.154.175.100', 443), 4: ('149.154.167.91', 443), 5: ('91.108.56.130', 443)}
            if sess.dc_id in dc_ips: sess.set_dc(sess.dc_id, *dc_ips[sess.dc_id])
            client = TelegramClient(sess, API_ID, API_HASH, timeout=15)
        await asyncio.wait_for(client.connect(), timeout=15)
        if not await client.is_user_authorized():
            await client.disconnect()
            return await message.answer(f"❌ {name} не авторизована", parse_mode="HTML")
        sess_str = StringSession.save(client.session)
        accounts[name] = client
        asyncio.create_task(asyncio.to_thread(db_save_session, name, sess_str))
        await message.answer(f"✅ {name} добавлен", parse_mode="HTML")
    except asyncio.TimeoutError:
        await message.answer("❌ Таймаут 15с", parse_mode="HTML")
    except Exception as e:
        await message.answer(f"❌ Ошибка: {e}", parse_mode="HTML")

# --- ОСТАЛЬНОЕ ---
@dp.callback_query(F.data == "list_acc")
async def list_acc(callback: types.CallbackQuery):
    txt = "Аккаунты:\n" + "\n".join(f"- {n}" for n in accounts) if accounts else "Нет."
    await send_menu(callback.message.chat.id, txt, reply_markup=main_menu(), message_to_delete=callback.message)
    await callback.answer()

@dp.callback_query(F.data == "list_users")
async def list_users(callback: types.CallbackQuery):
    txt = f"Юзеры ({len(parsed_users)}):\n" + "\n".join(f"- @{u}" for u in list(parsed_users)[:50]) if parsed_users else "Пусто."
    await send_menu(callback.message.chat.id, txt, reply_markup=main_menu(), message_to_delete=callback.message)
    await callback.answer()

@dp.callback_query(F.data == "start_parser")
async def ask_link(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer("Ссылка на чат:")
    await state.set_state(States.waiting_chat_link)
    await callback.answer()

@dp.message(States.waiting_chat_link)
async def get_link(message: types.Message, state: FSMContext):
    await state.update_data(link=message.text.strip())
    await message.answer("Лимит сообщений:")
    await state.set_state(States.waiting_limit)

@dp.message(States.waiting_limit)
async def do_parse(message: types.Message, state: FSMContext):
    limit = int(message.text)
    link = (await state.get_data())['link']
    parsed_users.clear()
    await message.answer("⏳ Парсинг...")
    try:
        entity = await main_client.get_entity(link)
        admins = set()
        try:
            res = await main_client(GetParticipantsRequest(entity, ChannelParticipantsAdmins(), 0, 100, 0))
            for p in res.users: admins.add(p.id)
        except: pass
        count = 0
        async for msg in main_client.iter_messages(entity, limit=limit):
            if msg.sender_id and msg.sender_id not in admins:
                sender = await msg.get_sender()
                if isinstance(sender, User) and not sender.bot and not sender.deleted and sender.username:
                    parsed_users.add(sender.username)
            count += 1
            if count % 100 == 0: await message.answer(f"Обработано {count}...")
        await send_menu(message.chat.id, f"✅ Собрано: {len(parsed_users)}", reply_markup=main_menu())
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    await state.clear()

@dp.callback_query(F.data == "start_spam")
async def spam_start(callback: types.CallbackQuery, state: FSMContext):
    if not parsed_users or not accounts: return await callback.answer("Нет юзеров или акков", show_alert=True)
    await callback.message.answer("Текст рассылки:")
    await state.set_state(States.waiting_spam_text)
    await callback.answer()

@dp.message(States.waiting_spam_text)
async def do_spam(message: types.Message, state: FSMContext):
    text = message.text
    await message.answer("⏳ Рассылка...")
    acc_list = list(accounts.items())
    idx = 0
    for u in parsed_users:
        name, client = acc_list[idx % len(acc_list)]
        try:
            await client.send_message(u, text)
            await message.answer(f"✅ @{u} <- {name}")
        except Exception as e:
            await message.answer(f"❌ @{u}: {e}")
        idx += 1
        await asyncio.sleep(5)
    await send_menu(message.chat.id, "Готово.", reply_markup=main_menu())
    await state.clear()

@dp.callback_query(F.data == "check_spam")
async def check_spam(callback: types.CallbackQuery):
    if not accounts: return await callback.message.answer("Нет акков.")
    await callback.message.answer("⏳ Проверка...")
    for name, client in accounts.items():
        try:
            sp = await client.get_entity('SpamBot')
            await client.send_message(sp, '/start')
            await asyncio.sleep(2)
            msg = (await client.get_messages(sp, limit=1))[0].text
            if "Good news" in msg or "не заблокирован" in msg.lower():
                await callback.message.answer(f"✅ {name}: чист")
            else:
                await callback.message.answer(f"⚠️ {name}: {msg[:100]}")
        except Exception as e:
            await callback.message.answer(f"❌ {name}: {e}")
        await asyncio.sleep(5)
    await callback.answer()

# --- WEBHOOK ---
async def on_startup(bot: Bot):
    await bot.set_webhook(WEBHOOK_URL)
    await download_logo()
    init_db()
    rows = await asyncio.to_thread(db_load_sessions)
    global main_client
    for name, sess_str in rows:
        if name == "main_parser":
            main_client = TelegramClient(StringSession(sess_str), API_ID, API_HASH)
            await main_client.connect()
        else:
            await load_account(name, sess_str)

async def on_shutdown(bot: Bot):
    await bot.delete_webhook()
    if main_client: await main_client.disconnect()

async def main():
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    app = web.Application()
    SimpleRequestHandler(dispatcher=dp, bot=bot).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 8080))).start()
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
