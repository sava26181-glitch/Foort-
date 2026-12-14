import os
import asyncio
import logging
import io
import psycopg2
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiogram.types import BufferedInputFile
from telethon import TelegramClient
from telethon.sessions import StringSession, SQLiteSession
from telethon.tl.types import User
from telethon.tl.functions.channels import GetParticipantsRequest
from telethon.tl.types import ChannelParticipantsAdmins

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")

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
LOGO_BYTES = None

class States(StatesGroup):
    waiting_main_phone = State()
    waiting_main_code = State()
    waiting_main_password = State()
    waiting_farm_phone = State()
    waiting_farm_code = State()
    waiting_farm_password = State()
    waiting_farm_name = State()
    waiting_chat_link = State()
    waiting_limit = State()
    waiting_spam_text = State()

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
        print("[DB] Таблица sessions готова.")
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

def db_delete_session(account_name):
    if not DATABASE_URL: return
    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("DELETE FROM sessions WHERE account_name = %s", (account_name,))
        conn.commit()
        cur.close()
        conn.close()
        print(f"[DB] Сессия {account_name} удалена.")
    except Exception as e:
        print(f"[DB] Ошибка удаления: {e}")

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
    import aiohttp
    async with aiohttp.ClientSession() as session:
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
            return await bot.send_photo(chat_id, BufferedInputFile(LOGO_BYTES, "logo.jpg"),
                                        caption=text, reply_markup=reply_markup, parse_mode="HTML")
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
    b.button(text="Сбросить парсер (main)", callback_data="reset_main", style="danger")
    b.button(text="Добавить аккаунт", callback_data="add_acc", style="primary")
    b.button(text="Удалить аккаунт", callback_data="del_acc_list", style="primary")
    b.button(text="Список аккаунтов", callback_data="list_acc", style="primary")
    b.button(text="Список юзеров", callback_data="list_users", style="primary")
    b.button(text="Парсер чата", callback_data="start_parser", style="primary")
    b.button(text="Рассылка", callback_data="start_spam", style="primary")
    b.button(text="Спамблок", callback_data="check_spam", style="primary")
    b.adjust(1)
    return b.as_markup()

# --- MAIN PARSER AUTH ---
@dp.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    await state.clear()
    global main_client
    if main_client is None:
        main_client = TelegramClient(StringSession(), API_ID, API_HASH)
        try:
            await main_client.connect()
        except Exception as e:
            return await message.answer(f"Ошибка: {e}")
    if await main_client.is_user_authorized():
        await send_menu(message.chat.id, "Панель управления фермой:",
                        reply_markup=main_menu(), message_to_delete=message)
    else:
        await message.answer("Введи номер телефона парсера (+7999...):")
        await state.set_state(States.waiting_main_phone)

@dp.message(States.waiting_main_phone)
async def auth_phone(message: types.Message, state: FSMContext):
    global main_client
    phone = message.text.strip()
    try:
        if main_client is None:
            main_client = TelegramClient(StringSession(), API_ID, API_HASH)
        if not main_client.is_connected():
            await main_client.connect()
        
        # Запрашиваем код через SMS, чтобы он не сгорал при пересылке в Telegram
        sent = await main_client.send_code_request(phone, force_sms=True)
        
        # Сохраняем сессию и phone_code_hash в FSM
        session_str = StringSession.save(main_client.session)
        await state.update_data(
            main_phone=phone,
            main_code_hash=sent.phone_code_hash,
            main_session=session_str
        )
        
        await message.answer("Код отправлен по SMS. Введи его сюда (если код пришёл в Telegram — обфусцируй, например, прибавь 10000 и потом вычти):")
        await state.set_state(States.waiting_main_code)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
        await state.clear()

@dp.message(States.waiting_main_code)
async def auth_code(message: types.Message, state: FSMContext):
    global main_client
    data = await state.get_data()
    phone = data.get('main_phone')
    code_hash = data.get('main_code_hash')
    session_str = data.get('main_session')
    
    if not phone or not code_hash or not session_str:
        await message.answer("Сессия входа потерялась. Начни заново через /start.")
        await state.clear()
        return
    
    code = message.text.replace(" ", "")
    try:
        if main_client is None:
            main_client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
        if not main_client.is_connected():
            await main_client.connect()
        
        await main_client.sign_in(phone, code, phone_code_hash=code_hash)
        sess = StringSession.save(main_client.session)
        asyncio.create_task(asyncio.to_thread(db_save_session, "main_parser", sess))
        await send_menu(message.chat.id, "Авторизован.", reply_markup=main_menu(), message_to_delete=message)
        await state.clear()
    except Exception as e:
        if "password" in str(e).lower() or "Two-step" in str(e):
            await message.answer("Пароль 2FA:")
            await state.set_state(States.waiting_main_password)
        else:
            await message.answer(f"Ошибка: {e}")
            await state.clear()

@dp.message(States.waiting_main_password)
async def auth_pass(message: types.Message, state: FSMContext):
    global main_client
    try:
        if main_client is None:
            main_client = TelegramClient(StringSession(), API_ID, API_HASH)
        if not main_client.is_connected():
            await main_client.connect()
        await main_client.sign_in(password=message.text)
        sess = StringSession.save(main_client.session)
        asyncio.create_task(asyncio.to_thread(db_save_session, "main_parser", sess))
        await send_menu(message.chat.id, "Авторизован.", reply_markup=main_menu(), message_to_delete=message)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    await state.clear()

@dp.callback_query(F.data == "get_main_session")
async def get_main_session(callback: types.CallbackQuery):
    global main_client
    if not main_client or not await main_client.is_user_authorized():
        return await callback.answer("Не авторизован", show_alert=True)
    s = StringSession.save(main_client.session)
    await callback.message.answer(f"<code>{s}</code>", parse_mode="HTML")
    await callback.answer()

# --- RESET MAIN PARSER ---
@dp.callback_query(F.data == "reset_main")
async def reset_main(callback: types.CallbackQuery, state: FSMContext):
    global main_client
    if main_client:
        try: await main_client.disconnect()
        except: pass
    main_client = None
    await asyncio.to_thread(db_delete_session, "main_parser")
    await callback.message.answer("Основной парсер сброшен. Введи новый номер телефона (+7999...):")
    await state.set_state(States.waiting_main_phone)
    await callback.answer()

# --- FARM ACCOUNT AUTH ---
@dp.callback_query(F.data == "add_acc")
async def add_acc_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer("Введи номер телефона аккаунта (+7999...):")
    await state.set_state(States.waiting_farm_phone)
    await callback.answer()

@dp.message(States.waiting_farm_phone)
async def farm_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip()
    await state.update_data(farm_phone=phone)
    try:
        temp_client = TelegramClient(StringSession(), API_ID, API_HASH)
        await temp_client.connect()
        sent = await temp_client.send_code_request(phone, force_sms=True)
        await state.update_data(farm_code_hash=sent.phone_code_hash)
        await state.update_data(farm_temp_session=StringSession.save(temp_client.session))
        await temp_client.disconnect()
        await message.answer("Код отправлен по SMS:")
        await state.set_state(States.waiting_farm_code)
    except Exception as e:
        await message.answer(f"Ошибка отправки кода: {e}")
        await state.clear()

@dp.message(States.waiting_farm_code)
async def farm_code(message: types.Message, state: FSMContext):
    data = await state.get_data()
    phone = data['farm_phone']
    code_hash = data['farm_code_hash']
    sess_str = data['farm_temp_session']
    code = message.text.replace(" ", "")
    try:
        client = TelegramClient(StringSession(sess_str), API_ID, API_HASH)
        await client.connect()
        await client.sign_in(phone, code, phone_code_hash=code_hash)
        new_sess = StringSession.save(client.session)
        await state.update_data(farm_new_session=new_sess)
        await state.update_data(farm_client_obj=client)
        await message.answer("Имя для аккаунта (латиница, без пробелов):")
        await state.set_state(States.waiting_farm_name)
    except Exception as e:
        if "password" in str(e).lower() or "Two-step" in str(e):
            await message.answer("Пароль 2FA:")
            await state.set_state(States.waiting_farm_password)
        else:
            await message.answer(f"Ошибка: {e}")
            await state.clear()

@dp.message(States.waiting_farm_password)
async def farm_pass(message: types.Message, state: FSMContext):
    data = await state.get_data()
    sess_str = data['farm_temp_session']
    try:
        client = TelegramClient(StringSession(sess_str), API_ID, API_HASH)
        await client.connect()
        await client.sign_in(password=message.text)
        new_sess = StringSession.save(client.session)
        await state.update_data(farm_new_session=new_sess)
        await state.update_data(farm_client_obj=client)
        await message.answer("Имя для аккаунта (латиница, без пробелов):")
        await state.set_state(States.waiting_farm_name)
    except Exception as e:
        await message.answer(f"Ошибка пароля: {e}")
        await state.clear()

@dp.message(States.waiting_farm_name)
async def farm_name(message: types.Message, state: FSMContext):
    name = message.text.strip().replace(" ", "_")
    data = await state.get_data()
    new_sess = data.get('farm_new_session')
    client = data.get('farm_client_obj')
    if not new_sess or not client:
        await message.answer("Сессия потерялась. Начни заново.")
        await state.clear()
        return
    accounts[name] = client
    asyncio.create_task(asyncio.to_thread(db_save_session, name, new_sess))
    await send_menu(message.chat.id, f"Аккаунт <b>{name}</b> добавлен в ферму и сохранён в БД.",
                    reply_markup=main_menu(), message_to_delete=message)
    await state.clear()

# --- DELETE FARM ACCOUNT ---
@dp.callback_query(F.data == "del_acc_list")
async def del_acc_list(callback: types.CallbackQuery):
    if not accounts:
        await callback.answer("Нет аккаунтов для удаления", show_alert=True)
        return
    b = InlineKeyboardBuilder()
    for name in accounts.keys():
        b.button(text=f"Удалить {name}", callback_data=f"del_acc_{name}", style="danger")
    b.button(text="Назад", callback_data="back_menu", style="primary")
    b.adjust(1)
    await send_menu(callback.message.chat.id, "Выбери аккаунт для удаления:",
                    reply_markup=b.as_markup(), message_to_delete=callback.message)
    await callback.answer()

@dp.callback_query(F.data.startswith("del_acc_"))
async def del_acc_do(callback: types.CallbackQuery):
    name = callback.data.split("del_acc_", 1)[1]
    if name not in accounts:
        await callback.answer("Не найден", show_alert=True)
        return
    try:
        client = accounts.pop(name)
        try: await client.disconnect()
        except: pass
        asyncio.create_task(asyncio.to_thread(db_delete_session, name))
        await callback.message.answer(f"Аккаунт <b>{name}</b> удалён из фермы и БД.", parse_mode="HTML")
    except Exception as e:
        await callback.message.answer(f"Ошибка удаления: {e}")
    await callback.answer()

@dp.callback_query(F.data == "back_menu")
async def back_menu(callback: types.CallbackQuery):
    await send_menu(callback.message.chat.id, "Панель управления фермой:",
                    reply_markup=main_menu(), message_to_delete=callback.message)
    await callback.answer()

# --- FILE SESSION HANDLER ---
@dp.message(F.document)
async def handle_session(message: types.Message):
    if message.from_user.id != ADMIN_ID: return
    doc = message.document
    if not (doc.file_name.endswith('.session') or doc.file_name.endswith('.txt')):
        await message.answer("Нужен .session или .txt.")
        return
    name = doc.file_name.rsplit('.', 1)[0]
    await message.answer(f"Скачиваю {doc.file_name}...")
    path = os.path.join(SESSIONS_DIR, doc.file_name)
    await message.download(destination=path)
    try:
        if doc.file_name.endswith('.txt'):
            with open(path) as f:
                sess_str = f.read().strip()
            client = TelegramClient(StringSession(sess_str), API_ID, API_HASH)
        else:
            sess = SQLiteSession(path)
            dc_ips = {1: ('149.154.175.53', 443), 2: ('149.154.167.51', 443),
                      3: ('149.154.175.100', 443), 4: ('149.154.167.91', 443),
                      5: ('91.108.56.130', 443)}
            if sess.dc_id in dc_ips:
                sess.set_dc(sess.dc_id, *dc_ips[sess.dc_id])
            client = TelegramClient(sess, API_ID, API_HASH, timeout=15)
        await asyncio.wait_for(client.connect(), timeout=15)
        if not await client.is_user_authorized():
            await client.disconnect()
            await message.answer(f"{name} не авторизована.")
            return
        sess_str = StringSession.save(client.session)
        accounts[name] = client
        asyncio.create_task(asyncio.to_thread(db_save_session, name, sess_str))
        await message.answer(f"{name} добавлен.")
    except asyncio.TimeoutError:
        await message.answer("Таймаут 15с.")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")

# --- OTHER MENU ---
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
    await message.answer("Парсинг...")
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
        await send_menu(message.chat.id, f"Собрано: {len(parsed_users)}", reply_markup=main_menu())
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    await state.clear()

@dp.callback_query(F.data == "start_spam")
async def spam_start(callback: types.CallbackQuery, state: FSMContext):
    if not parsed_users or not accounts:
        return await callback.answer("Нет юзеров или акков", show_alert=True)
    await callback.message.answer("Текст рассылки:")
    await state.set_state(States.waiting_spam_text)
    await callback.answer()

@dp.message(States.waiting_spam_text)
async def do_spam(message: types.Message, state: FSMContext):
    text = message.text
    await message.answer("Рассылка...")
    acc_list = list(accounts.items())
    idx = 0
    for u in parsed_users:
        name, client = acc_list[idx % len(acc_list)]
        try:
            await client.send_message(u, text)
            await message.answer(f"@{u} <- {name}")
        except Exception as e:
            await message.answer(f"@{u}: {e}")
        idx += 1
        await asyncio.sleep(5)
    await send_menu(message.chat.id, "Готово.", reply_markup=main_menu())
    await state.clear()

@dp.callback_query(F.data == "check_spam")
async def check_spam(callback: types.CallbackQuery):
    if not accounts:
        return await callback.message.answer("Нет акков.")
    await callback.message.answer("Проверка...")
    for name, client in accounts.items():
        try:
            sp = await client.get_entity('SpamBot')
            await client.send_message(sp, '/start')
            await asyncio.sleep(2)
            msg = (await client.get_messages(sp, limit=1))[0].text
            if "Good news" in msg or "не заблокирован" in msg.lower():
                await callback.message.answer(f"{name}: чист")
            else:
                await callback.message.answer(f"{name}: {msg[:100]}")
        except Exception as e:
            await callback.message.answer(f"{name}: {e}")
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
