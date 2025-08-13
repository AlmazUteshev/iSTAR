import asyncio
import os
import aiosqlite
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import (
    InlineKeyboardButton, InlineKeyboardMarkup, 
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
)
from aiogram.client.default import DefaultBotProperties
from dotenv import load_dotenv

# --- Кнопка "Пропустить" ---
skip_kb = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="Пропустить")]],
    resize_keyboard=True,
    one_time_keyboard=True
)

# --- Универсальный вывод для сообщений/редактирования
async def safe_edit_or_send(message, text, reply_markup=None):
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except Exception:
        await message.answer(text, reply_markup=reply_markup)

# --- Настройки
load_dotenv()
API_TOKEN = os.getenv('BOT_TOKEN')
ADMIN_ID = int(os.getenv('ADMIN_ID', '0'))
DB_PATH = "products_orders.db"

user_carts = {}
user_waiting_phone = set()
admin_add_product_state = {}
admin_edit_product_state = {}
admin_broadcast_wait = set()
admin_delete_state = {}

bot = Bot(token=API_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
dp = Dispatcher()

# --- ИНИЦИАЛИЗАЦИЯ БД
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                price INTEGER,
                description TEXT,
                photo_id TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT,
                full_name TEXT,
                phone TEXT,
                items TEXT,
                total INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY
            )
        """)
        await db.commit()

# --- КЛАВИАТУРЫ
def main_menu(is_admin=False):
    kb = [
        [InlineKeyboardButton(text="Каталог iPhone", callback_data="catalog")],
        [InlineKeyboardButton(text="Моя корзина", callback_data="cart")],
        [InlineKeyboardButton(text="О нас", callback_data="about")],
        [InlineKeyboardButton(text="Контакты", callback_data="contacts")]
    ]
    if is_admin:
        kb.append([InlineKeyboardButton(text="⚡️ Админ-панель", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=kb)

async def get_catalog_keyboard():
    kb = []
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT id, name, price FROM products") as cursor:
            async for row in cursor:
                kb.append([InlineKeyboardButton(
                    text=f"{row[1]} - {row[2]}₸", callback_data=f"item_{row[0]}")])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="main")])
    return InlineKeyboardMarkup(inline_keyboard=kb)

def item_keyboard(item_id, is_admin=False):
    kb = [
        [
            InlineKeyboardButton(text="🛒 В корзину", callback_data=f"add_{item_id}"),
            InlineKeyboardButton(text="⬅️ Назад", callback_data="catalog")
        ]
    ]
    if is_admin:
        kb[0].insert(0, InlineKeyboardButton(text="❌ Удалить", callback_data=f"del_{item_id}"))
    return InlineKeyboardMarkup(inline_keyboard=kb)

def cart_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Оформить заказ", callback_data="order")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="main")]
    ])

async def get_product(product_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT id, name, price, description, photo_id FROM products WHERE id=?", (product_id,)) as cursor:
            row = await cursor.fetchone()
            return row  # (id, name, price, desc, photo_id)

# --- ОБРАБОТЧИКИ

@dp.message(Command("start"))
async def start_handler(message: types.Message):
    user_id = message.from_user.id
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))
        await db.commit()
    is_admin = (user_id == ADMIN_ID)
    await message.answer("Добро пожаловать в магазин iPhone!\nВыберите действие:", reply_markup=main_menu(is_admin))

@dp.callback_query(F.data == "main")
async def main_menu_handler(callback: types.CallbackQuery):
    is_admin = (callback.from_user.id == ADMIN_ID)
    await safe_edit_or_send(callback.message, "Главное меню:", reply_markup=main_menu(is_admin))

@dp.callback_query(F.data == "catalog")
async def catalog_handler(callback: types.CallbackQuery):
    kb = await get_catalog_keyboard()
    await safe_edit_or_send(callback.message, "Каталог iPhone:", reply_markup=kb)

@dp.callback_query(F.data.startswith("item_"))
async def item_handler(callback: types.CallbackQuery):
    item_id = int(callback.data.split("_")[1])
    item = await get_product(item_id)
    if item:
        user_is_admin = callback.from_user.id == ADMIN_ID
        ikb = item_keyboard(item_id, is_admin=user_is_admin)
        short_caption = f"<b>{item[1]}</b>\n\nЦена: {item[2]}₸"
        desc = item[3] if item[3] else ""
        if item[4]:
            try:
                await callback.message.delete()
            except:
                pass
            await bot.send_photo(
                chat_id=callback.from_user.id,
                photo=item[4],
                caption=short_caption,
                reply_markup=ikb,
                parse_mode="HTML"
            )
            if desc:
                await bot.send_message(
                    chat_id=callback.from_user.id,
                    text=desc
                )
        else:
            caption = f"<b>{item[1]}</b>\n\n{item[3]}\n\nЦена: {item[2]}₸"
            await safe_edit_or_send(callback.message, caption, reply_markup=ikb)

@dp.callback_query(lambda c: c.data.startswith("add_") and c.data.split("_")[1].isdigit())
async def add_cart_handler(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    item_id = int(callback.data.split("_")[1])
    item = await get_product(item_id)
    if not item:
        await callback.answer("Товар не найден!")
        return
    user_carts.setdefault(user_id, [])
    user_carts[user_id].append({
        "id": item[0], "name": item[1], "price": item[2], "desc": item[3]
    })
    await callback.answer("Добавлено в корзину!")
    await safe_edit_or_send(callback.message, "Товар добавлен в корзину. Посмотреть корзину?", reply_markup=cart_keyboard())

@dp.callback_query(F.data == "add_product")
async def admin_add_product(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!")
        return
    admin_add_product_state[callback.from_user.id] = {'step': 1}
    await safe_edit_or_send(callback.message, "Введите название нового товара:", reply_markup=skip_kb)

@dp.callback_query(F.data == "edit_product")
async def admin_edit_product(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!")
        return
    kb = []
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT id, name FROM products") as cursor:
            async for row in cursor:
                kb.append([InlineKeyboardButton(
                    text=f"Редактировать: {row[1]}", callback_data=f"edit_{row[0]}")])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel")])
    await safe_edit_or_send(callback.message, "Выберите товар для редактирования:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(lambda c: c.data.startswith("edit_") and c.data.split("_")[1].isdigit())
async def admin_edit_product_select(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!")
        return
    product_id = int(callback.data.split("_")[1])
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT name, price, description, photo_id FROM products WHERE id=?", (product_id,)) as cursor:
            row = await cursor.fetchone()
    if not row:
        await callback.answer("Товар не найден!")
        return
    admin_edit_product_state[callback.from_user.id] = {
        'id': product_id,
        'step': 1,
        'name': row[0],
        'price': row[1],
        'desc': row[2],
        'photo_id': row[3]
    }
    await safe_edit_or_send(callback.message, f"Текущее название: {row[0]}\nВведите новое или нажмите 'Пропустить':", reply_markup=skip_kb)

@dp.callback_query(F.data == "cart")
async def cart_handler(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    cart = user_carts.get(user_id, [])
    is_admin = (user_id == ADMIN_ID)
    if not cart:
        await safe_edit_or_send(callback.message, "Ваша корзина пуста.", reply_markup=main_menu(is_admin))
        return
    text = "🛒 <b>Ваша корзина:</b>\n\n"
    total = 0
    for item in cart:
        text += f"- {item['name']} — {item['price']}₸\n"
        total += item['price']
    text += f"\n<b>Итого: {total}₸</b>"
    await safe_edit_or_send(callback.message, text, reply_markup=cart_keyboard())

@dp.callback_query(F.data == "contacts")
async def contacts_handler(callback: types.CallbackQuery):
    await safe_edit_or_send(
        callback.message,
        "Контакты для связи:\nhttps://wa.me/qr/S337N7DGTNHPH1\n+7 778 578 5910",
        reply_markup=main_menu(is_admin=(callback.from_user.id == ADMIN_ID))
    )

@dp.callback_query(F.data == "about")
async def about_handler(callback: types.CallbackQuery):
    text = (
        "ℹ️ <b>О нашем магазине</b>\n\n"
        "Мы — профессиональный магазин смартфонов Apple iPhone.\n"
        "✅ Только оригинальные устройства\n"
        "✅ Гарантия и поддержка\n"
        "✅ Быстрая доставка по всему Казахстану\n\n"
        "Вопросы? Пишите https://wa.me/qr/S337N7DGTNHPH1 или звоните +7 778 578 5910."
    )
    await safe_edit_or_send(
        callback.message,
        text,
        reply_markup=main_menu(is_admin=(callback.from_user.id == ADMIN_ID))
    )

@dp.callback_query(F.data == "order")
async def order_handler(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    cart = user_carts.get(user_id, [])
    if not cart:
        await safe_edit_or_send(callback.message, "Ваша корзина пуста.", reply_markup=main_menu(is_admin=(user_id == ADMIN_ID)))
        return
    user_waiting_phone.add(user_id)
    await safe_edit_or_send(
        callback.message,
        "Введите ваш номер телефона для оформления заказа:",
        reply_markup=ReplyKeyboardRemove()
    )
    await bot.send_message(
        user_id,
        "Пожалуйста, отправьте номер телефона в ответ на это сообщение."
    )

@dp.message()
async def phone_and_admin_actions(message: types.Message):
    user_id = message.from_user.id

    # === ADMIN: Редактирование товара ===
    if user_id == ADMIN_ID and user_id in admin_edit_product_state:
        state = admin_edit_product_state[user_id]
        # 1. Название
        if state['step'] == 1:
            if not (message.text and message.text.lower().strip() == "пропустить"):
                state['name'] = message.text.strip()
            state['step'] = 2
            await message.answer(
                f"Текущая цена: {state['price']}\nВведите новую цену или нажмите 'Пропустить':",
                reply_markup=skip_kb
            )
            return
        # 2. Цена
        if state['step'] == 2:
            if not (message.text and message.text.lower().strip() == "пропустить"):
                try:
                    price = int(message.text.strip())
                    if price <= 0: raise ValueError
                    state['price'] = price
                except:
                    await message.answer("Ошибка! Введите корректное целое число или нажмите 'Пропустить':", reply_markup=skip_kb)
                    return
            state['step'] = 3
            await message.answer(
                f"Текущее описание: {state['desc'][:200]}{'...' if len(state['desc'])>200 else ''}\nВведите новое описание или нажмите 'Пропустить':",
                reply_markup=skip_kb
            )
            return
        # 3. Описание
        if state['step'] == 3:
            if not (message.text and message.text.lower().strip() == "пропустить"):
                state['desc'] = message.text.strip()
            state['step'] = 4
            await message.answer("Пришлите новое фото или нажмите 'Пропустить' для сохранения старого:", reply_markup=skip_kb)
            return
        # 4. Фото
        if state['step'] == 4:
            if message.photo:
                state['photo_id'] = message.photo[-1].file_id
            elif message.text and message.text.lower().strip() == "пропустить":
                pass  # photo_id не меняем
            else:
                await message.answer("Пришлите фото или нажмите 'Пропустить':", reply_markup=skip_kb)
                return
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "UPDATE products SET name=?, price=?, description=?, photo_id=? WHERE id=?",
                    (state['name'], state['price'], state['desc'], state['photo_id'], state['id'])
                )
                await db.commit()
            await message.answer("Товар успешно обновлён!", reply_markup=main_menu(is_admin=True))
            del admin_edit_product_state[user_id]
            return

    # === ADMIN: Добавление товара ===
    if user_id == ADMIN_ID and user_id in admin_add_product_state:
        state = admin_add_product_state[user_id]
        # 1. Название
        if state['step'] == 1:
            state['name'] = message.text.strip()
            state['step'] = 2
            await message.answer("Введите цену (только число, без валюты):", reply_markup=skip_kb)
            return
        # 2. Цена
        if state['step'] == 2:
            try:
                price = int(message.text.strip())
                if price <= 0: raise ValueError
                state['price'] = price
                state['step'] = 3
                await message.answer("Введите описание товара:", reply_markup=skip_kb)
            except:
                await message.answer("Ошибка! Введите корректное целое число для цены или нажмите 'Пропустить':", reply_markup=skip_kb)
            return
        # 3. Описание
        if state['step'] == 3:
            state['desc'] = message.text.strip()
            state['step'] = 4
            await message.answer(
                "Отправьте фото товара одним сообщением или нажмите 'Пропустить':",
                reply_markup=skip_kb
            )
            return
        # 4. Фото
        if state['step'] == 4:
            file_id = None
            if message.photo:
                file_id = message.photo[-1].file_id
            elif message.text and message.text.lower().strip() == 'пропустить':
                file_id = None
            else:
                await message.answer("Пришлите фото или нажмите 'Пропустить':", reply_markup=skip_kb)
                return
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "INSERT INTO products (name, price, description, photo_id) VALUES (?, ?, ?, ?)",
                    (state['name'], state['price'], state['desc'], file_id)
                )
                await db.commit()
            await message.answer(
                f"Товар успешно добавлен!\n\n<b>{state['name']}</b>\n{state['desc']}\nЦена: {state['price']}₸",
                reply_markup=main_menu(is_admin=True)
            )
            del admin_add_product_state[user_id]
            return

    # === ADMIN: рассылка ===
    if user_id == ADMIN_ID and user_id in admin_broadcast_wait:
        async with aiosqlite.connect(DB_PATH) as db:
            async with db.execute("SELECT user_id FROM users") as cursor:
                user_ids = [row[0] for row in await cursor.fetchall()]
        for uid in user_ids:
            try:
                await bot.send_message(uid, f"📢 Сообщение от администратора:\n\n{message.text}")
            except Exception:
                continue
        await message.answer("Рассылка завершена.", reply_markup=main_menu(is_admin=True))
        admin_broadcast_wait.discard(user_id)
        return

    # === USER: ввод телефона для заказа ===
    if user_id in user_waiting_phone:
        cart = user_carts.get(user_id, [])
        if not cart:
            await message.answer("Ваша корзина пуста!", reply_markup=main_menu(is_admin=(user_id == ADMIN_ID)))
            user_waiting_phone.discard(user_id)
            return
        phone = message.text.strip()
        total = sum(item['price'] for item in cart)
        items_str = "; ".join([f"{item['name']}({item['price']})" for item in cart])
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT INTO orders (user_id, username, full_name, phone, items, total) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, message.from_user.username or '', message.from_user.full_name, phone, items_str, total)
            )
            await db.commit()
        await message.answer(
            f"Спасибо! Ваш заказ оформлен.\nНомер: {phone}\nСумма: {total}₸\nМы свяжемся с вами для подтверждения.",
            reply_markup=main_menu(is_admin=(user_id == ADMIN_ID))
        )
        user_carts[user_id] = []
        user_waiting_phone.discard(user_id)

@dp.callback_query(F.data == "admin_panel")
async def admin_panel_handler(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Все заказы", callback_data="view_orders")],
        [InlineKeyboardButton(text="📢 Рассылка", callback_data="broadcast")],
        [InlineKeyboardButton(text="➕ Добавить товар", callback_data="add_product")],
        [InlineKeyboardButton(text="✏️ Редактировать товар", callback_data="edit_product")],
        [InlineKeyboardButton(text="🗑 Удалить товар", callback_data="delete_product")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data="main")]
    ])
    await safe_edit_or_send(callback.message, "⚡️ Админ-панель:", reply_markup=kb)

@dp.callback_query(F.data == "delete_product")
async def admin_delete_product(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!")
        return
    kb = []
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT id, name FROM products") as cursor:
            async for row in cursor:
                kb.append([InlineKeyboardButton(
                    text=f"Удалить: {row[1]}", callback_data=f"delete_{row[0]}")])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="admin_panel")])
    admin_delete_state[callback.from_user.id] = True
    await safe_edit_or_send(callback.message, "Выберите товар для удаления:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))

@dp.callback_query(F.data.startswith("delete_"))
async def delete_product_action(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID or not admin_delete_state.get(callback.from_user.id):
        await callback.answer("Нет доступа!")
        return
    prod_id = int(callback.data.split("_")[1])
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM products WHERE id=?", (prod_id,))
        await db.commit()
    await callback.answer("Товар удален")
    del admin_delete_state[callback.from_user.id]
    await admin_delete_product(callback)  # Показать список ещё раз

@dp.callback_query(F.data == "view_orders")
async def view_orders_handler(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT * FROM orders ORDER BY id DESC") as cursor:
            orders = await cursor.fetchall()
    if not orders:
        await safe_edit_or_send(callback.message, "Заказов пока нет.", reply_markup=main_menu(is_admin=True))
        return
    text = "📦 <b>Список заказов:</b>\n\n"
    for idx, order in enumerate(orders, 1):
        text += (
            f"{idx}) {order[3]} (@{order[2]})\n"
            f"Тел: {order[4]}\n"
            f"Товары: {order[5]}\n"
            f"Сумма: {order[6]}₸\n\n"
        )
    await safe_edit_or_send(callback.message, text, reply_markup=main_menu(is_admin=True))

@dp.callback_query(F.data == "broadcast")
async def broadcast_handler(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа!")
        return
    admin_broadcast_wait.add(callback.from_user.id)
    await safe_edit_or_send(callback.message, "Введите текст рассылки одним сообщением:")

async def main():
    await init_db()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
