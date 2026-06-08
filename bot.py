import json
import os
import random
import re
from dataclasses import dataclass
from typing import Optional

import sqlite3

DB_PATH = "bot.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        phone TEXT NOT NULL,
        cart TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    conn.commit()
    conn.close()

def save_order_to_db(user_id, phone, cart):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO orders (user_id, phone, cart) VALUES (?, ?, ?)",
        (user_id, phone, json.dumps(cart, ensure_ascii=False))
    )
    order_id = cur.lastrowid
    conn.commit()
    conn.close()
    return order_id


import vk_api
from dotenv import load_dotenv
from vk_api.exceptions import ApiError
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll
from vk_api.keyboard import VkKeyboard, VkKeyboardColor


load_dotenv()

VK_GROUP_TOKEN = os.getenv("VK_GROUP_TOKEN")
VK_GROUP_ID = os.getenv("VK_GROUP_ID")
ORDER_CHAT_ID = os.getenv("ORDER_CHAT_ID")
OPERATOR_CHAT_ID = os.getenv("OPERATOR_CHAT_ID")


@dataclass(frozen=True)
class Product:
    id: str
    title: str
    description: str
    price: float
    unit: str
    min_quantity: int
    photo_id: Optional[str] = None


PRODUCTS = [
    Product(
        id="screws",
        title="Крепежные изделия",
        description="Саморезы для строительных и монтажных работ. Минимальная партия: 300 шт.",
        price=2.5,
        unit="шт.",
        min_quantity=300,
        photo_id=os.getenv("PHOTO_SCREWS") or None,
    ),
    Product(
        id="foam",
        title="Монтажная пена",
        description="Пена для герметизации швов и монтажа конструкций. Минимальная партия: 100 шт.",
        price=550,
        unit="шт.",
        min_quantity=100,
        photo_id=os.getenv("PHOTO_FOAM") or None,
    ),
    Product(
        id="gloves",
        title="Расходные материалы",
        description="Рабочие перчатки для строительных и складских работ. Минимальная партия: 200 шт.",
        price=13.4,
        unit="шт.",
        min_quantity=200,
        photo_id=os.getenv("PHOTO_GLOVES") or None,
    ),
    Product(
        id="dowels",
        title="Дюбели универсальные",
        description="Крепеж для бетона, кирпича и газобетона. Минимальная партия: 500 шт.",
        price=3.2,
        unit="шт.",
        min_quantity=500,
        photo_id=os.getenv("PHOTO_DOWELS") or None,
    ),
    Product(
        id="tape",
        title="Лента малярная",
        description="Бумажная клейкая лента для отделочных работ. Минимальная партия: 80 шт.",
        price=95,
        unit="шт.",
        min_quantity=80,
        photo_id=os.getenv("PHOTO_TAPE") or None,
    ),
]

PRODUCTS_BY_ID = {product.id: product for product in PRODUCTS}
carts: dict[int, dict[str, int]] = {}
user_states: dict[int, str] = {}
pending_products: dict[int, str] = {}
order_requests: list[dict] = []


def make_payload(command: str, product_id: Optional[str] = None) -> str:
    payload = {"command": command}
    if product_id:
        payload["product_id"] = product_id
    return json.dumps(payload, ensure_ascii=False)


def main_keyboard() -> str:
    keyboard = VkKeyboard(one_time=False, inline=False)
    keyboard.add_button(
        "Информация о компании",
        color=VkKeyboardColor.PRIMARY,
        payload=make_payload("company"),
    )
    keyboard.add_line()
    keyboard.add_button(
        "Товары и цены",
        color=VkKeyboardColor.SECONDARY,
        payload=make_payload("catalog"),
    )
    keyboard.add_line()
    keyboard.add_button(
        "Доставка и оплата",
        color=VkKeyboardColor.SECONDARY,
        payload=make_payload("delivery"),
    )
    keyboard.add_button(
        "FAQ",
        color=VkKeyboardColor.SECONDARY,
        payload=make_payload("faq"),
    )
    keyboard.add_line()
    keyboard.add_button(
        "Сделать заказ",
        color=VkKeyboardColor.POSITIVE,
        payload=make_payload("order"),
    )
    keyboard.add_button(
        "Корзина",
        color=VkKeyboardColor.SECONDARY,
        payload=make_payload("cart"),
    )
    keyboard.add_line()
    keyboard.add_button(
        "Вопрос оператору",
        color=VkKeyboardColor.NEGATIVE,
        payload=make_payload("operator"),
    )
    return keyboard.get_keyboard()


def start_keyboard() -> str:
    keyboard = VkKeyboard(one_time=False, inline=False)
    keyboard.add_button("Начать", color=VkKeyboardColor.POSITIVE, payload=make_payload("start"))
    return keyboard.get_keyboard()


def order_controls_keyboard() -> str:
    keyboard = VkKeyboard(one_time=False, inline=False)
    keyboard.add_button("Корзина", color=VkKeyboardColor.PRIMARY, payload=make_payload("cart"))
    keyboard.add_button("Оформить заказ", color=VkKeyboardColor.POSITIVE, payload=make_payload("checkout"))
    keyboard.add_line()
    keyboard.add_button("Очистить корзину", color=VkKeyboardColor.NEGATIVE, payload=make_payload("clear_cart"))
    keyboard.add_button("Вопрос оператору", color=VkKeyboardColor.SECONDARY, payload=make_payload("operator"))
    keyboard.add_line()
    keyboard.add_button("Главное меню", color=VkKeyboardColor.SECONDARY, payload=make_payload("start"))
    return keyboard.get_keyboard()


def carousel_template() -> str:
    elements = []
    for product in PRODUCTS:
        element = {
            "title": product.title,
            "description": f"От {product.min_quantity} {product.unit}. Цена {format_price(product.price)} руб./{product.unit}",
            "buttons": [
                {
                    "action": {
                        "type": "text",
                        "label": "Добавить в заказ",
                        "payload": make_payload("add", product.id),
                    }
                },
                {
                    "action": {
                        "type": "text",
                        "label": "Убрать из заказа",
                        "payload": make_payload("remove", product.id),
                    }
                }
            ],
        }
        if product.photo_id:
            element["photo_id"] = product.photo_id
        elements.append(element)
    return json.dumps({"type": "carousel", "elements": elements}, ensure_ascii=False)


def format_price(value: float) -> str:
    amount = float(value)
    if amount.is_integer():
        return str(int(amount))
    return str(amount).replace(".", ",")


def send_message(vk, user_id: int, message: str, keyboard: Optional[str] = None, template: Optional[str] = None) -> None:
    if keyboard and template:
        send_message(vk, user_id, message, template=template)
        send_message(vk, user_id, "Используйте кнопки ниже для работы с заказом.", keyboard=keyboard)
        return

    params = {
        "user_id": user_id,
        "message": message,
        "random_id": random.randint(1, 2_147_483_647),
    }
    if keyboard:
        params["keyboard"] = keyboard
    if template:
        params["template"] = template
    try:
        vk.messages.send(**params)
    except ApiError as error:
        error_text = str(error)
        if template and "invalid photo ratio" in error_text:
            params["template"] = remove_carousel_photos(template)
            vk.messages.send(**params)
            print("VK отклонил фото в карусели из-за пропорций. Карусель отправлена без изображений.")
            return
        raise


def remove_carousel_photos(template: str) -> str:
    data = json.loads(template)
    for element in data.get("elements", []):
        element.pop("photo_id", None)
    return json.dumps(data, ensure_ascii=False)


def chat_peer_id(chat_id: Optional[str]) -> Optional[int]:
    if not chat_id:
        return None

    try:
        value = int(chat_id)
    except ValueError:
        print(f"Неверный ID внутреннего чата: {chat_id}")
        return None
    if value >= 2_000_000_000:
        return value
    return 2_000_000_000 + value


def send_chat_message(vk, chat_id: Optional[str], message: str) -> None:
    peer_id = chat_peer_id(chat_id)
    if not peer_id:
        print("Внутренний чат не указан в .env, уведомление не отправлено.")
        return

    try:
        vk.messages.send(
            peer_id=peer_id,
            message=message,
            random_id=random.randint(1, 2_147_483_647),
        )
    except Exception as error:
        print(f"Не удалось отправить уведомление во внутренний чат {peer_id}: {error}")


def company_info() -> str:
    return (
        "ООО «ИМПЕРИЯ ОПТ» — действующая компания, зарегистрированная в Рязани.\n\n"
        "Основной вид деятельности — оптовая торговля строительными материалами и изделиями.\n"
        "Телефон ООО «ИМПЕРИЯ ОПТ»: +7 915 592-28-93.\n"
        "Юридический адрес компании: 390026, Рязанская область, г. о. Рязань, ул. Стройкова, д. 83."
    )


def catalog_text() -> str:
    lines = ["Товары и цены ООО «ИМПЕРИЯ ОПТ»:"]
    for product in PRODUCTS:
        total = product.price * product.min_quantity
        lines.append(
            f"\n- {product.title}: {product.description} "
            f"Цена: {format_price(product.price)} руб./{product.unit} "
            f"Минимальная партия: {product.min_quantity} {product.unit} "
            f"Сумма партии: {format_price(total)} руб."
        )
    return "\n".join(lines)


def delivery_payment_text() -> str:
    return (
        "Доставка и оплата:\n\n"
        "- Самовывоз: г. Рязань, ул. Стройкова, д. 83.\n"
        "- Доставка по Рязани и Рязанской области согласовывается с менеджером.\n"
        "- Для оптовых клиентов возможна доставка транспортной компанией.\n"
        "- Оплата: безналичный расчет, наличный расчет при самовывозе или по счету для юридических лиц.\n"
        "- Срок сборки заказа зависит от объема партии и наличия товара на складе."
    )


def faq_text() -> str:
    return (
        "Частые вопросы:\n\n"
        "1. Можно ли заказать меньше минимальной партии?\n"
        "Обычно бот рассчитывает заказ от минимальной оптовой партии. Исключения можно уточнить у оператора.\n\n"
        "2. Как узнать точное наличие товара?\n"
        "Добавьте товар в корзину и оформите заявку. Оператор проверит склад и свяжется с вами.\n\n"
        "3. Можно ли получить счет на организацию?\n"
        "Да, для юридических лиц возможна оплата по счету.\n\n"
        "4. Как быстро отвечает оператор?\n"
        "Заявка передается оператору после оформления заказа или нажатия кнопки «Вопрос оператору»."
    )


def request_product_quantity(user_id: int, product_id: str) -> str:
    product = PRODUCTS_BY_ID.get(product_id)
    if not product:
        return "Товар не найден. Откройте раздел «Сделать заказ» и выберите товар из карусели."

    user_states[user_id] = "awaiting_quantity"
    pending_products[user_id] = product_id
    return (
        f"Вы выбрали: {product.title}.\n"
        f"Цена: {format_price(product.price)} руб./{product.unit}\n"
        f"Минимальная оптовая партия: {product.min_quantity} {product.unit}\n\n"
        f"Напишите нужное количество цифрами. Например: {product.min_quantity}"
    )


def parse_quantity(text: str) -> Optional[int]:
    match = re.search(r"\d+", text.replace(" ", ""))
    if not match:
        return None
    quantity = int(match.group())
    if quantity <= 0:
        return None
    return quantity


def add_to_cart(user_id: int, product_id: str, quantity: int) -> str:
    product = PRODUCTS_BY_ID.get(product_id)
    if not product:
        return "Товар не найден. Откройте раздел «Сделать заказ» и выберите товар из карусели."

    cart = carts.setdefault(user_id, {})
    cart[product_id] = cart.get(product_id, 0) + quantity
    user_states.pop(user_id, None)
    pending_products.pop(user_id, None)

    min_note = ""
    if quantity < product.min_quantity:
        min_note = (
            f"\nВнимание: указанное количество меньше минимальной оптовой партии "
            f"({product.min_quantity} {product.unit}). Оператор уточнит возможность такого заказа."
        )

    return (
        f"Добавлено в заказ: {product.title}, {quantity} {product.unit}.\n"
        f"Текущее количество: {cart[product_id]} {product.unit}."
        f"{min_note}"
    )


def remove_from_cart(user_id: int, product_id: str) -> str:
    product = PRODUCTS_BY_ID.get(product_id)
    cart = carts.get(user_id, {})
    if not product or product_id not in cart:
        return "Этого товара нет в корзине."

    del cart[product_id]
    return f"Товар «{product.title}» удален из корзины."


def cart_text(user_id: int) -> str:
    cart = carts.get(user_id, {})
    if not cart:
        return "Корзина пока пустая. Нажмите «Сделать заказ» и добавьте товары из карусели."

    total = 0.0
    lines = ["Ваш заказ:"]
    for product_id, quantity in cart.items():
        product = PRODUCTS_BY_ID[product_id]
        subtotal = product.price * quantity
        total += subtotal
        lines.append(
            f"- {product.title}: {quantity} {product.unit} x "
            f"{format_price(product.price)} руб. = {format_price(subtotal)} руб."
        )
    lines.append(f"\nИтого: {format_price(total)} руб.")
    lines.append("Для оформления нажмите «Оформить заказ».")
    return "\n".join(lines)


def order_details_text(cart: dict[str, int]) -> str:
    total = 0.0
    lines = []
    for product_id, quantity in cart.items():
        product = PRODUCTS_BY_ID[product_id]
        subtotal = product.price * quantity
        total += subtotal
        lines.append(
            f"- {product.title}: {quantity} {product.unit} x "
            f"{format_price(product.price)} руб. = {format_price(subtotal)} руб."
        )
    lines.append(f"\nИтого: {format_price(total)} руб.")
    return "\n".join(lines)


def checkout_text(user_id: int) -> str:
    if not carts.get(user_id):
        return "Корзина пустая. Сначала добавьте товары через раздел «Сделать заказ»."
    user_states[user_id] = "awaiting_phone"
    return (
        f"{cart_text(user_id)}\n\n"
        "Напишите ваш номер телефона одним сообщением. Оператор свяжется с вами для подтверждения заказа."
    )


def looks_like_phone(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    return len(digits) >= 10


def confirm_order(user_id: int, phone: str) -> str:
    order_number = save_order_to_db(user_id, phone, carts.get(user_id, {}).copy())
    order_requests.append(
        {
            "number": order_number,
            "user_id": user_id,
            "phone": phone,
            "cart": carts.get(user_id, {}).copy(),
        }
    )
    carts[user_id] = {}
    user_states.pop(user_id, None)
    pending_products.pop(user_id, None)
    return (
        f"Заявка №{order_number} оформлена.\n"
        f"Телефон для связи: {phone}\n\n"
        "Передали заявку оператору. Он проверит наличие товара и свяжется с вами для подтверждения."
    )


def notify_order_chat(vk, order: dict) -> None:
    message = (
        f"Новая заявка №{order['number']}\n"
        f"Клиент VK: https://vk.com/id{order['user_id']}\n"
        f"Телефон: {order['phone']}\n\n"
        f"Состав заказа:\n{order_details_text(order['cart'])}"
    )
    send_chat_message(vk, ORDER_CHAT_ID, message)


def notify_operator_chat(vk, user_id: int, text: str) -> None:
    question = text.strip() if text.strip() else "Клиент нажал кнопку «Вопрос оператору»."
    message = (
        "Новый вопрос оператору\n"
        f"Клиент VK: https://vk.com/id{user_id}\n"
        f"Сообщение: {question}"
    )
    send_chat_message(vk, OPERATOR_CHAT_ID, message)


def cancel_input_state(user_id: int) -> None:
    user_states.pop(user_id, None)
    pending_products.pop(user_id, None)


def parse_payload(raw_payload: Optional[str]) -> dict:
    if not raw_payload:
        return {}
    try:
        return json.loads(raw_payload)
    except json.JSONDecodeError:
        return {}


def detect_command(text: str) -> str:
    normalized = text.strip().lower()
    if normalized in {"начать", "старт", "меню", "главное меню"}:
        return "start"
    if "компан" in normalized or "информац" in normalized:
        return "company"
    if "товар" in normalized or "цен" in normalized or "прайс" in normalized:
        return "catalog"
    if "достав" in normalized or "оплат" in normalized:
        return "delivery"
    if "faq" in normalized or "част" in normalized:
        return "faq"
    if "заказ" in normalized:
        return "order"
    if "корзин" in normalized:
        return "cart"
    if "оператор" in normalized or "вопрос" in normalized:
        return "operator"
    return "unknown"


def handle_event(vk, user_id: int, text: str, payload: dict) -> None:
    if user_states.get(user_id) == "awaiting_quantity" and not payload:
        product_id = pending_products.get(user_id)
        product = PRODUCTS_BY_ID.get(product_id or "")
        quantity = parse_quantity(text)

        if product and quantity:
            send_message(
                vk,
                user_id,
                add_to_cart(user_id, product.id, quantity),
                keyboard=order_controls_keyboard(),
            )
        elif product:
            send_message(
                vk,
                user_id,
                f"Напишите количество цифрами. Например: {product.min_quantity}",
                keyboard=order_controls_keyboard(),
            )
        else:
            user_states.pop(user_id, None)
            pending_products.pop(user_id, None)
            send_message(
                vk,
                user_id,
                "Не удалось определить товар. Откройте раздел «Сделать заказ» и выберите товар заново.",
                keyboard=order_controls_keyboard(),
            )
        return

    if user_states.get(user_id) == "awaiting_phone" and not payload:
        if looks_like_phone(text):
            response = confirm_order(user_id, text)
            notify_order_chat(vk, order_requests[-1])
            send_message(vk, user_id, response, keyboard=main_keyboard())
        else:
            send_message(
                vk,
                user_id,
                "Пожалуйста, отправьте номер телефона для связи. Например: +7 915 592-28-93.",
                keyboard=order_controls_keyboard(),
            )
        return

    command = payload.get("command") or detect_command(text)

    if command == "start":
        cancel_input_state(user_id)
        send_message(
            vk,
            user_id,
            "Здравствуйте! Вас приветствует чат-бот ООО «ИМПЕРИЯ ОПТ». Выберите нужный раздел.",
            keyboard=main_keyboard(),
        )
    elif command == "company":
        send_message(vk, user_id, company_info(), keyboard=main_keyboard())
    elif command == "catalog":
        send_message(vk, user_id, catalog_text(), keyboard=main_keyboard())
    elif command == "delivery":
        send_message(vk, user_id, delivery_payment_text(), keyboard=main_keyboard())
    elif command == "faq":
        send_message(vk, user_id, faq_text(), keyboard=main_keyboard())
    elif command == "order":
        cancel_input_state(user_id)
        send_message(
            vk,
            user_id,
            "Выберите товары из карусели и нажмите «Добавить в заказ».",
            keyboard=order_controls_keyboard(),
            template=carousel_template(),
        )
    elif command == "add":
        send_message(
            vk,
            user_id,
            request_product_quantity(user_id, payload.get("product_id", "")),
            keyboard=order_controls_keyboard(),
        )
    elif command == "remove":
        send_message(
            vk,
            user_id,
            remove_from_cart(user_id, payload.get("product_id", "")),
            keyboard=order_controls_keyboard(),
        )
    elif command == "cart":
        send_message(vk, user_id, cart_text(user_id), keyboard=order_controls_keyboard())
    elif command == "checkout":
        pending_products.pop(user_id, None)
        send_message(vk, user_id, checkout_text(user_id), keyboard=order_controls_keyboard())
    elif command == "clear_cart":
        carts[user_id] = {}
        cancel_input_state(user_id)
        send_message(vk, user_id, "Корзина очищена.", keyboard=main_keyboard())
    elif command == "operator":
        cancel_input_state(user_id)
        notify_operator_chat(vk, user_id, text)
        send_message(vk, user_id, "Передали заявку оператору.", keyboard=main_keyboard())
    else:
        send_message(
            vk,
            user_id,
            "Не совсем понял запрос. Нажмите «Начать», чтобы открыть меню.",
            keyboard=start_keyboard(),
        )


def validate_settings() -> None:
    if not VK_GROUP_TOKEN:
        raise RuntimeError("Не указан VK_GROUP_TOKEN. Заполните файл .env.")
    if not VK_GROUP_ID:
        raise RuntimeError("Не указан VK_GROUP_ID. Заполните файл .env.")


def main() -> None:
    validate_settings()
    init_db()
    vk_session = vk_api.VkApi(token=VK_GROUP_TOKEN)
    vk = vk_session.get_api()
    longpoll = VkBotLongPoll(vk_session, int(VK_GROUP_ID))

    print("Бот ООО «ИМПЕРИЯ ОПТ» запущен. Ожидаю сообщения VK...")
    for event in longpoll.listen():
        if event.type != VkBotEventType.MESSAGE_NEW:
            continue
        message = event.object.message
        user_id = message["from_id"]
        text = message.get("text", "")
        payload = parse_payload(message.get("payload"))
        handle_event(vk, user_id, text, payload)


if __name__ == "__main__":
    main()
