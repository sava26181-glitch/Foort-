import os
import asyncio
import logging
import zipfile
import shutil
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import User
from telethon.tl.functions.channels import GetParticipantsRequest
from telethon.tl.types import ChannelParticipantsAdmins
from tdata_reader import read_tdata

# --- НАСТРОЙКИ ---
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID"))
API_ID = int(os.getenv("API_ID"))
API_HASH = os.getenv("API_HASH")

# URL для вебхука (Render подставит свой)
WEBHOOK_HOST = os.getenv("RENDER_EXTERNAL_URL", "https://твой-сайт.onrender.com")
WEBHOOK_PATH = "/webhook"
WEBHOOK_URL = f"{WEBHOOK_HOST}{WEBHOOK_PATH}"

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

class States(StatesGroup):
    waiting_main_phone = State()
    waiting_main_code = State()
    waiting_main_password = State()
    waiting_name = State()
    waiting_file = State()
    waiting_chat_link = State()
    waiting_limit = State()
    waiting_spam_text = State()

# --- КОНВЕРТАЦИЯ TDATA ---
def extract_session_from_tdata(zip_path, account_name):
    extract_dir = f"temp_{account_name}"
    try:
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            zip_ref.extractall(extract_dir)
        
        tdata_path = None
        for root, dirs, files in os.walk(extract_dir):
            if "key_datas" in files:
                tdata_path = root
                break
        
        if not tdata_path:
            return None, "Не найдена папка tdata."

        acc = read_tdata(tdata_path)
        return acc.to_string_session(), None
    except Exception as e:
        return None, str(e)
    finally:
        if os.path.exists(extract_dir):
            shutil.rmtree(extract_dir)

# --- ЗАГРУЗКА СЕССИЙ ---
async def load_account_from_string(session_string, account_name):
    client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    await client.connect()
    if await client.is_user_authorized():
        accounts[account_name] = client
        return client
    await client.disconnect()
    return None

async def load_account(account_name):
    session_path = os.path.join(SESSIONS_DIR, f"{account_name}.session")
    if not os.path.exists(session_path): return None
    client = TelegramClient(session_path, API_ID, API_HASH)
    await client.connect()
    if await client.is_user_authorized():
        accounts[account_name] = client
        return client
    await client.disconnect()
    return None

# --- КЛАВИАТУРЫ ---
def main_menu():
    builder = InlineKeyboardBuilder()
    builder.button(text="Загрузить аккаунт (tdata)", callback_data="upload_acc")
    builder.button(text="Список аккаунтов", callback_data="list_acc")
    builder.button(text="Парсер чата", callback_data="start_parser")
    builder.button(text="Начать рассылку", callback_data="start_spam")
    builder.adjust(2, 2)
    return builder.as_markup()

# --- АВТОРИЗАЦИЯ ---
@dp.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    
    global main_client
    
    if main_client is None:
        main_client = TelegramClient('main_parser', API_ID, API_HASH)
    
    if not main_client.is_connected():
        try:
            await main_client.connect()
        except Exception as e:
            await message.answer(f"Ошибка подключения к Telegram: {e}")
            return

    if await main_client.is_user_authorized():
        await message.answer("Меню управления фермой:", reply_markup=main_menu())
    else:
        await message.answer("Для работы нужен основной аккаунт-парсер.\nВведи номер телефона в формате +79991234567:")
        await state.set_state(States.waiting_main_phone)

@dp.message(States.waiting_main_phone)
async def auth_phone(message: types.Message, state: FSMContext):
    global main_phone, main_code_hash, main_client
    main_phone = message.text.strip()
    
    try:
        if not main_client.is_connected():
            await main_client.connect()
            
        sent_code = await main_client.send_code_request(main_phone)
        main_code_hash = sent_code.phone_code_hash
        await message.answer("Код отправлен. Введи его сюда (можно с пробелом, если пришел так):")
        await state.set_state(States.waiting_main_code)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
        await state.clear()

@dp.message(States.waiting_main_code)
async def auth_code(message: types.Message, state: FSMContext):
    global main_client
    code = message.text.replace(" ", "")
    
    try:
        if not main_client.is_connected():
            await main_client.connect()
            
        await main_client.sign_in(main_phone, code, phone_code_hash=main_code_hash)
        await message.answer("✅ Аккаунт-парсер авторизован!", reply_markup=main_menu())
        await state.clear()
    except Exception as e:
        if "Two-step verification" in str(e) or "password" in str(e).lower():
            await message.answer("Включена двухфакторка. Введи облачный пароль:")
            await state.set_state(States.waiting_main_password)
        else:
            await message.answer(f"Ошибка: {e}")
            await state.clear()

@dp.message(States.waiting_main_password)
async def auth_password(message: types.Message, state: FSMContext):
    global main_client
    password = message.text
    
    try:
        await main_client.sign_in(password=password)
        await message.answer("✅ Аккаунт-парсер авторизован!", reply_markup=main_menu())
        await state.clear()
    except Exception as e:
        await message.answer(f"Ошибка пароля: {e}")
        await state.clear()

# --- ОСТАЛЬНЫЕ ХЕНДЛЕРЫ ---
@dp.callback_query(F.data == "upload_acc")
async def ask_name(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer("Введи имя для нового аккаунта (латиницей):")
    await state.set_state(States.waiting_name)
    await callback.answer()

@dp.message(States.waiting_name)
async def process_name(message: types.Message, state: FSMContext):
    await state.update_data(account_name=message.text)
    await message.answer("Отправь .zip архив с папкой tdata.")
    await state.set_state(States.waiting_file)

@dp.message(States.waiting_file, F.document)
async def process_file(message: types.Message, state: FSMContext):
    data = await state.get_data()
    name = data.get("account_name")
    if not message.document.file_name.endswith('.zip'):
        await message.answer("Нужен .zip.")
        return

    zip_path = f"temp_{name}.zip"
    await message.download(destination=zip_path)
    await message.answer("Конвертирую...")
    
    session_string, error = extract_session_from_tdata(zip_path, name)
    if error:
        await message.answer(f"Ошибка: {error}")
        os.remove(zip_path)
        return
    
    os.remove(zip_path)
    
    client = await load_account_from_string(session_string, name)
    if client:
        client.session.save()
        await message.answer(f"✅ Аккаунт {name} добавлен.")
    else:
        await message.answer(f"❌ Ошибка авторизации.")
    await state.clear()

@dp.callback_query(F.data == "list_acc")
async def list_accs(callback: types.CallbackQuery):
    if not accounts:
        await callback.message.answer("Нет аккаунтов.")
    else:
        text = "Аккаунты:\n" + "\n".join([f"- {n}" for n in accounts])
        await callback.message.answer(text)
    await callback.answer()

# --- ПАРСЕР ---
@dp.callback_query(F.data == "start_parser")
async def ask_chat_link(callback: types.CallbackQuery, state: FSMContext):
    if not main_client or not await main_client.is_user_authorized():
        await callback.message.answer("Основной аккаунт не готов.")
        return
    await callback.message.answer("Отправь ссылку на чат (например: https://t.me/chatname):")
    await state.set_state(States.waiting_chat_link)
    await callback.answer()

@dp.message(States.waiting_chat_link)
async def process_link(message: types.Message, state: FSMContext):
    await state.update_data(chat_link=message.text.strip())
    await message.answer("Сколько последних сообщений спарсить? (Введи число, например: 1000):")
    await state.set_state(States.waiting_limit)

@dp.message(States.waiting_limit)
async def process_limit(message: types.Message, state: FSMContext):
    global parsed_users
    try:
        limit = int(message.text)
    except:
        await message.answer("Введи число.")
        return
    
    data = await state.get_data()
    link = data.get('chat_link')
    
    await message.answer(f"Сканирую последние {limit} сообщений...")
    parsed_users.clear()
    
    try:
        entity = await main_client.get_entity(link)
        
        admins = set()
        try:
            result = await main_client(GetParticipantsRequest(
                channel=entity,
                filter=ChannelParticipantsAdmins(),
                offset=0,
                limit=100,
                hash=0
            ))
            for participant in result.users:
                admins.add(participant.id)
        except:
            pass

        count = 0
        async for msg in main_client.iter_messages(entity, limit=limit):
            if not msg.sender_id: continue
            if msg.sender_id in admins: continue
                
            sender = await msg.get_sender()
            if isinstance(sender, User) and not sender.bot and not sender.deleted:
                if sender.username:
                    parsed_users.add(sender.username)
            
            count += 1
            if count % 100 == 0:
                await message.answer(f"Обработано {count} сообщений...")

        await message.answer(f"✅ Парсинг завершен.\nСобрано юзернеймов: {len(parsed_users)}")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    
    await state.clear()

# --- РАССЫЛКА ---
@dp.callback_query(F.data == "start_spam")
async def ask_spam_text(callback: types.CallbackQuery, state: FSMContext):
    if not parsed_users:
        await callback.message.answer("Сначала спарси чат.")
        return
    if not accounts:
        await callback.message.answer("Нет аккаунтов для рассылки.")
        return
    
    await callback.message.answer(f"Введи текст рассылки для {len(parsed_users)} юзеров:")
    await state.set_state(States.waiting_spam_text)
    await callback.answer()

@dp.message(States.waiting_spam_text)
async def do_spam(message: types.Message, state: FSMContext):
    text = message.text
    await message.answer("Рассылка запущена...")
    
    acc_list = list(accounts.items())
    acc_index = 0
    
    for username in parsed_users:
        acc_name, client = acc_list[acc_index]
        try:
            await client.send_message(username, text)
            await message.answer(f"✅ {username} <- {acc_name}")
        except Exception as e:
            await message.answer(f"❌ {username} ошибка: {e}")
        
        acc_index = (acc_index + 1) % len(acc_list)
        await asyncio.sleep(5)
    
    await message.answer("Рассылка завершена.")
    await state.clear()

# --- WEBHOOK ---
async def on_startup(bot: Bot):
    await bot.set_webhook(WEBHOOK_URL)
    print(f"Webhook установлен: {WEBHOOK_URL}")

    # Запуск клиента
    global main_client
    main_client = TelegramClient('main_parser', API_ID, API_HASH)
    try:
        await main_client.connect()
        if await main_client.is_user_authorized():
            print("Основной аккаунт авторизован.")
        else:
            print("Основной аккаунт ждет ввода номера в боте.")
    except Exception as e:
        print(f"Ошибка подключения: {e}")

    # Автозагрузка остальных сессий
    for file in os.listdir(SESSIONS_DIR):
        if file.endswith('.session'):
            name = file.replace('.session', '')
            await load_account(name)

async def on_shutdown(bot: Bot):
    await bot.delete_webhook()
    if main_client:
        await main_client.disconnect()

async def main():
    # Настройка вебхука
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    app = web.Application()
    webhook_requests_handler = SimpleRequestHandler(dispatcher=dp, bot=bot)
    webhook_requests_handler.register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 8080)))
    await site.start()

    print("Сервер запущен на порту 8080")
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
