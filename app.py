import os
import asyncio
import logging
import io
from aiohttp import web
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
ADMIN_ID = int(os.getenv("ADMIN_ID"))
API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")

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

class States(StatesGroup):
    waiting_main_phone = State()
    waiting_main_code = State()
    waiting_main_password = State()
    waiting_chat_link = State()
    waiting_limit = State()
    waiting_spam_text = State()

# --- ЗАГРУЗКА КАРТИНКИ ---
async def download_logo():
    global LOGO_BYTES
    import aiohttp
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(LOGO_URL) as resp:
                if resp.status == 200:
                    LOGO_BYTES = await resp.read()
        except Exception as e:
            logging.error(f"Ошибка загрузки лого: {e}")

# --- ОТПРАВКА С КАРТИНКОЙ ---
async def send_menu(chat_id, text, reply_markup=None, message_to_delete=None):
    if message_to_delete:
        try: await message_to_delete.delete()
        except: pass
    
    if LOGO_BYTES:
        photo = BufferedInputFile(LOGO_BYTES, filename="logo.jpg")
        try:
            return await bot.send_photo(chat_id, photo, caption=text, reply_markup=reply_markup, parse_mode="HTML")
        except Exception as e:
            logging.error(f"Ошибка фото: {e}")
            
    return await bot.send_message(chat_id, text, reply_markup=reply_markup, parse_mode="HTML")

# --- ЗАГРУЗКА СЕССИЙ ---
async def load_account(account_name, session_string=None):
    if session_string:
        # Если передана строка StringSession
        client = TelegramClient(StringSession(session_string), API_ID, API_HASH)
    else:
        # Если грузим из файла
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
    builder.button(text="Получить мою сессию (main)", callback_data="get_main_session", style="primary")
    builder.button(text="Список аккаунтов", callback_data="list_acc", style="primary")
    builder.button(text="Список юзернеймов", callback_data="list_users", style="primary")
    builder.button(text="Парсер чата", callback_data="start_parser", style="primary")
    builder.button(text="Начать рассылку", callback_data="start_spam", style="primary")
    builder.button(text="Проверка на спамблок", callback_data="check_spam", style="primary")
    builder.adjust(1)
    return builder.as_markup()

# --- АВТОРИЗАЦИЯ ОСНОВНОГО ---
@dp.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID: return
    await state.clear()
    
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
        await send_menu(message.chat.id, "Панель управления фермой:\n\n<b>Кидай мне файлы .session, чтобы добавить аккаунты в ферму.</b>", reply_markup=main_menu(), message_to_delete=message)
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
        await message.answer("Код отправлен. Введи его сюда:")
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
        await send_menu(message.chat.id, "✅ Аккаунт-парсер авторизован!\nНажми кнопку ниже, чтобы получить свою сессию.", reply_markup=main_menu(), message_to_delete=message)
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
        await send_menu(message.chat.id, "✅ Аккаунт-парсер авторизован!\nНажми кнопку ниже, чтобы получить свою сессию.", reply_markup=main_menu(), message_to_delete=message)
        await state.clear()
    except Exception as e:
        await message.answer(f"Ошибка пароля: {e}")
        await state.clear()

# --- КНОПКА ПОЛУЧИТЬ СЕССИЮ ---
@dp.callback_query(F.data == "get_main_session")
async def get_main_session(callback: types.CallbackQuery):
    global main_client
    if not main_client or not await main_client.is_user_authorized():
        await callback.message.answer("Основной аккаунт не авторизован.")
        return

    session_string = main_client.session.save()
    
    # Если строка не слишком длинная, шлем текстом
    if len(session_string) < 4000:
        text = (
            "<b>Твоя сессия (StringSession):</b>\n\n"
            f"<code>{session_string}</code>\n\n"
            "Скопируй эту строку и сохрани. Для восстановления перешли ее боту."
        )
        await callback.message.answer(text, parse_mode="HTML")
    else:
        # Если длинная, шлем файлом
        file = types.InputFile(io.BytesIO(session_string.encode()), filename="main_session.txt")
        await callback.message.answer_document(file, caption="Твоя сессия. Сохрани файл.")
        
    await callback.answer()

# --- ЛОВЛЯ .SESSION ФАЙЛОВ И СТРОК ---
@dp.message(F.document)
async def handle_session_file(message: types.Message):
    if message.from_user.id != ADMIN_ID: return
    
    doc = message.document
    if not doc.file_name.endswith('.session') and not doc.file_name.endswith('.txt'):
        await message.answer("Пожалуйста, отправь файл с расширением <b>.session</b> или <b>.txt</b>.")
        return

    name = doc.file_name.rsplit('.', 1)[0]
    
    path = os.path.join(SESSIONS_DIR, doc.file_name)
    await message.download(destination=path)
    
    # Если это txt (StringSession), читаем и логинимся
    if doc.file_name.endswith('.txt'):
        with open(path, 'r') as f:
            session_str = f.read().strip()
        client = await load_account(name, session_string=session_str)
    else:
        client = await load_account(name)
        
    if client:
        await message.answer(f"✅ Аккаунт <b>{name}</b> успешно добавлен в ферму и готов к работе!")
    else:
        await message.answer(f"❌ Не удалось загрузить сессию <b>{name}</b>. Файл поврежден или недействителен.")

# --- ОСТАЛЬНЫЕ ХЕНДЛЕРЫ ---
@dp.callback_query(F.data == "list_acc")
async def list_accs(callback: types.CallbackQuery):
    if not accounts:
        await callback.message.answer("Нет аккаунтов.")
    else:
        text = "<b>Аккаунты в ферме:</b>\n" + "\n".join([f"- <code>{n}</code>" for n in accounts])
        await send_menu(callback.message.chat.id, text, reply_markup=main_menu(), message_to_delete=callback.message)
    await callback.answer()

@dp.callback_query(F.data == "list_users")
async def list_users(callback: types.CallbackQuery):
    if not parsed_users:
        await callback.message.answer("Список пуст. Сначала спарси чат.")
    else:
        users_list = list(parsed_users)[:50]
        text = f"<b>Спарсенные юзернеймы (всего {len(parsed_users)}):</b>\n\n" + "\n".join([f"- @{u}" for u in users_list])
        if len(parsed_users) > 50:
            text += "\n...и другие."
        await send_menu(callback.message.chat.id, text, reply_markup=main_menu(), message_to_delete=callback.message)
    await callback.answer()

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

        await send_menu(message.chat.id, f"✅ Парсинг завершен.\nСобрано: {len(parsed_users)}", reply_markup=main_menu(), message_to_delete=message)
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    
    await state.clear()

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
            await message.answer(f"✅ @{username} <- {acc_name}")
        except Exception as e:
            await message.answer(f"❌ @{username} ошибка: {e}")
        
        acc_index = (acc_index + 1) % len(acc_list)
        await asyncio.sleep(5)
    
    await send_menu(message.chat.id, "Рассылка завершена.", reply_markup=main_menu(), message_to_delete=message)
    await state.clear()

@dp.callback_query(F.data == "check_spam")
async def check_spam(callback: types.CallbackQuery):
    if not accounts:
        await callback.message.answer("Нет аккаунтов для проверки.")
        return
    
    await callback.message.answer("Проверяю аккаунты на спамблок...")
    
    for name, client in accounts.items():
        try:
            spambot = await client.get_entity('SpamBot')
            await client.send_message(spambot, '/start')
            await asyncio.sleep(2)
            msgs = await client.get_messages(spambot, limit=1)
            status = msgs[0].text if msgs else "Нет ответа"
            
            if "Good news" in status or "не заблокирован" in status.lower():
                await callback.message.answer(f"✅ {name}: чист")
            elif "limited" in status.lower() or "ограничен" in status.lower():
                await callback.message.answer(f"⚠️ {name}: СПАМБЛОК\n{status[:100]}")
            else:
                await callback.message.answer(f"❓ {name}: {status[:50]}")
        except Exception as e:
            await callback.message.answer(f"❌ {name}: {e}")
        await asyncio.sleep(5)
    await callback.answer()

# --- WEBHOOK ---
async def on_startup(bot: Bot):
    await bot.set_webhook(WEBHOOK_URL)
    await download_logo()
    print(f"Webhook установлен: {WEBHOOK_URL}")

    global main_client
    main_client = TelegramClient('main_parser', API_ID, API_HASH)
    try:
        await main_client.connect()
        print("Основной аккаунт подключен.")
    except Exception as e:
        print(f"Ошибка подключения: {e}")

    for file in os.listdir(SESSIONS_DIR):
        if file.endswith('.session'):
            name = file.replace('.session', '')
            await load_account(name)
            print(f"Загружен аккаунт: {name}")

async def on_shutdown(bot: Bot):
    await bot.delete_webhook()
    if main_client:
        await main_client.disconnect()

async def main():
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

    print(f"Сервер запущен на порту {os.getenv('PORT', 8080)}")
    await asyncio.Event().wait()

if __name__ == "__main__":
    asyncio.run(main())
