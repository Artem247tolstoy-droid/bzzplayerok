import os
import sqlite3
import logging
from datetime import datetime, timezone, timedelta
from functools import wraps

from telegram import Update, ReplyKeyboardMarkup, LabeledPrice
from telegram.ext import (
    Application, CommandHandler, ContextTypes,
    PreCheckoutQueryHandler, MessageHandler, filters
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "bzzplayerok.sqlite3")
PRICE_STARS = 150
SUBSCRIPTION_DAYS = 30
TRIAL_DAYS = 3
CURRENCY = "XTR"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bzzplayerok")


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def now_dt():
    return datetime.now(timezone.utc)


def now():
    return now_dt().isoformat(timespec="seconds")


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS stock (
            sku TEXT PRIMARY KEY, title TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 0 CHECK(quantity >= 0),
            updated_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS orders (
            order_id TEXT PRIMARY KEY, sku TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK(quantity > 0),
            status TEXT NOT NULL CHECK(status IN ('new','paid','completed','cancelled')),
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL,
            event TEXT NOT NULL, created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS subscriptions (
            user_id INTEGER PRIMARY KEY, trial_started_at TEXT NOT NULL,
            premium_until TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS payments (
            charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL, currency TEXT NOT NULL, created_at TEXT NOT NULL)""")


def is_owner(user_id):
    return OWNER_ID != 0 and user_id == OWNER_ID


def subscription_state(user_id):
    if is_owner(user_id):
        return "owner", None
    with db() as c:
        row = c.execute("SELECT * FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()
        if row is None:
            c.execute("INSERT INTO subscriptions(user_id,trial_started_at,premium_until) VALUES(?,?,NULL)",
                      (user_id, now()))
            return "trial", now_dt() + timedelta(days=TRIAL_DAYS)
    if row["premium_until"]:
        until = datetime.fromisoformat(row["premium_until"])
        if until > now_dt():
            return "premium", until
    trial_end = datetime.fromisoformat(row["trial_started_at"]) + timedelta(days=TRIAL_DAYS)
    if trial_end > now_dt():
        return "trial", trial_end
    return "expired", None


def access_required(fn):
    @wraps(fn)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        if not user:
            return
        state, until = subscription_state(user.id)
        if state == "expired":
            await update.effective_message.reply_text(
                "Пробный период закончился. Все функции бота заблокированы. "
                "Для доступа оформи Premium: /buy")
            return
        return await fn(update, context)
    return wrapped


def admin_only(fn):
    @wraps(fn)
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        if not user or (user.id not in ADMIN_IDS and not is_owner(user.id)):
            if update.effective_message:
                await update.effective_message.reply_text("Доступ закрыт.")
            return
        return await fn(update, context)
    return wrapped


def split_args(message_text, count):
    raw = message_text.split(maxsplit=1)
    if len(raw) < 2:
        return None
    parts = [p.strip() for p in raw[1].split("|")]
    return parts if len(parts) == count and all(parts) else None


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    state, until = subscription_state(user.id)
    if state == "expired":
        await update.message.reply_text("Пробный период закончился. Все функции заблокированы. Оплата Premium: /buy")
        return
    if state == "owner":
        access = "Владелец: бесплатный доступ навсегда."
    else:
        access = f"{'Пробный Premium' if state == 'trial' else 'Premium активен'} до {until:%d.%m.%Y %H:%M UTC}."
    keyboard = [["/stock", "/sales"], ["/status", "/help"], ["/buy", "/plan"]]
    await update.message.reply_text(
        "bzzplayerok — панель учёта заказов и остатков.\n" + access +
        "\nЗаказы и оплаты отмечаются вручную после проверки в Playerok. "
        "Не добавляй сюда пароли, cookies, recovery-коды или 2FA-коды.",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True))


async def plan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state, until = subscription_state(update.effective_user.id)
    if state == "owner":
        msg = "Владелец: Premium бесплатно навсегда."
    elif state == "expired":
        msg = f"Пробный период: {TRIAL_DAYS} дня. Сейчас доступ заблокирован. Premium: {PRICE_STARS} Stars за {SUBSCRIPTION_DAYS} дней. Команда /buy."
    else:
        msg = f"Тариф: {state}. Доступ до {until:%d.%m.%Y %H:%M UTC}. Premium: {PRICE_STARS} Stars / {SUBSCRIPTION_DAYS} дней."
    await update.effective_message.reply_text(msg)


async def buy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if is_owner(update.effective_user.id):
        await update.message.reply_text("Для владельца Premium бесплатен навсегда.")
        return
    await context.bot.send_invoice(
        chat_id=update.effective_chat.id,
        title="bzzplayerok Premium",
        description=f"Полный доступ ко всем функциям на {SUBSCRIPTION_DAYS} дней.",
        payload=f"bzzplayerok-premium-{update.effective_user.id}",
        currency=CURRENCY,
        prices=[LabeledPrice(f"Premium на {SUBSCRIPTION_DAYS} дней", PRICE_STARS)],
        provider_token=""
    )


async def precheckout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.pre_checkout_query
    expected = f"bzzplayerok-premium-{query.from_user.id}"
    if query.invoice_payload != expected or query.currency != CURRENCY or query.total_amount != PRICE_STARS:
        await query.answer(ok=False, error_message="Платёж не прошёл проверку. Открой /buy и попробуй снова.")
        return
    await query.answer(ok=True)


async def successful_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    payment = update.message.successful_payment
    user_id = update.effective_user.id
    if payment.invoice_payload != f"bzzplayerok-premium-{user_id}" or payment.currency != CURRENCY or payment.total_amount != PRICE_STARS:
        log.error("Rejected unexpected payment payload/user=%s", user_id)
        return
    charge_id = payment.telegram_payment_charge_id
    with db() as c:
        exists = c.execute("SELECT 1 FROM payments WHERE charge_id=?", (charge_id,)).fetchone()
        if exists:
            await update.message.reply_text("Этот платёж уже учтён.")
            return
        row = c.execute("SELECT premium_until FROM subscriptions WHERE user_id=?", (user_id,)).fetchone()
        current = datetime.fromisoformat(row["premium_until"]) if row and row["premium_until"] else now_dt()
        base = max(current, now_dt())
        until = base + timedelta(days=SUBSCRIPTION_DAYS)
        c.execute("""INSERT INTO subscriptions(user_id,trial_started_at,premium_until)
            VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET premium_until=excluded.premium_until""",
            (user_id, now(), until.isoformat(timespec="seconds")))
        c.execute("INSERT INTO payments(charge_id,user_id,amount,currency,created_at) VALUES(?,?,?,?,?)",
                  (charge_id, user_id, payment.total_amount, payment.currency, now()))
    await update.message.reply_text(f"Premium активирован до {until:%d.%m.%Y %H:%M UTC}. Доступ открыт.")


@access_required
@admin_only
async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Команды:\n/add SKU | название | количество — добавить остаток\n"
        "/stock — остатки\n/order ID | SKU | количество — записать заказ\n"
        "/paid ID — отметить проверенную оплату и списать остаток\n"
        "/complete ID — закрыть оплаченный заказ\n/cancel ID — отменить заказ\n"
        "/sales — последние заказы\n/status — сводка\n/plan — тариф")


@access_required
@admin_only
async def add_stock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = split_args(update.message.text, 3)
    if not parts:
        await update.message.reply_text("Формат: /add SKU | название | количество")
        return
    sku, title, qty_s = parts
    try:
        qty = int(qty_s)
        if qty < 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Количество должно быть целым числом >= 0.")
        return
    with db() as c:
        c.execute("""INSERT INTO stock(sku,title,quantity,updated_at) VALUES(?,?,?,?)
            ON CONFLICT(sku) DO UPDATE SET title=excluded.title,
            quantity=stock.quantity+excluded.quantity, updated_at=excluded.updated_at""",
            (sku, title, qty, now()))
    await update.message.reply_text(f"Остаток обновлён: {sku} (+{qty}).")


@access_required
@admin_only
async def stock(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as c:
        rows = c.execute("SELECT sku,title,quantity FROM stock ORDER BY sku").fetchall()
    if not rows:
        await update.message.reply_text("Склад пуст. Добавь позицию командой /add.")
        return
    await update.message.reply_text("Остатки:\n" + "\n".join(
        f"{r['sku']} — {r['title']}: {r['quantity']} шт." for r in rows))


@access_required
@admin_only
async def new_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = split_args(update.message.text, 3)
    if not parts:
        await update.message.reply_text("Формат: /order ID | SKU | количество")
        return
    order_id, sku, qty_s = parts
    try:
        qty = int(qty_s)
        if qty <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Количество должно быть целым числом больше нуля.")
        return
    with db() as c:
        item = c.execute("SELECT quantity FROM stock WHERE sku=?", (sku,)).fetchone()
        if not item:
            await update.message.reply_text("Такого SKU нет на складе.")
            return
        if item["quantity"] < qty:
            await update.message.reply_text(f"Недостаточно остатка: доступно {item['quantity']}.")
            return
        try:
            c.execute("INSERT INTO orders(order_id,sku,quantity,status,created_at,updated_at) VALUES(?,?,?,'new',?,?)",
                      (order_id, sku, qty, now(), now()))
            c.execute("INSERT INTO events(order_id,event,created_at) VALUES(?,?,?)", (order_id, "created", now()))
        except sqlite3.IntegrityError:
            await update.message.reply_text("Такой ID заказа уже есть.")
            return
    await update.message.reply_text(f"Заказ {order_id} записан. Статус: new.")


async def set_status(update: Update, context: ContextTypes.DEFAULT_TYPE, target: str):
    if len(context.args) != 1:
        await update.message.reply_text(f"Формат: /{target} ID")
        return
    order_id = context.args[0]
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE order_id=?", (order_id,)).fetchone()
        if not order:
            await update.message.reply_text("Заказ не найден.")
            return
        if target == "paid" and order["status"] != "new":
            await update.message.reply_text("Оплату можно отметить только для нового заказа.")
            return
        if target == "completed" and order["status"] != "paid":
            await update.message.reply_text("Закрыть можно только заказ со статусом paid.")
            return
        if target == "cancelled" and order["status"] in ("completed", "cancelled"):
            await update.message.reply_text("Этот заказ уже закрыт.")
            return
        if target == "paid":
            cur = c.execute("UPDATE stock SET quantity=quantity-?, updated_at=? WHERE sku=? AND quantity>=?",
                            (order["quantity"], now(), order["sku"], order["quantity"]))
            if cur.rowcount != 1:
                await update.message.reply_text("Остатка уже не хватает; заказ не изменён.")
                return
        c.execute("UPDATE orders SET status=?, updated_at=? WHERE order_id=?", (target, now(), order_id))
        c.execute("INSERT INTO events(order_id,event,created_at) VALUES(?,?,?)", (order_id, target, now()))
    await update.message.reply_text(f"Заказ {order_id}: статус {target}.")


@access_required
@admin_only
async def paid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await set_status(update, context, "paid")


@access_required
@admin_only
async def complete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await set_status(update, context, "completed")


@access_required
@admin_only
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await set_status(update, context, "cancelled")


@access_required
@admin_only
async def sales(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as c:
        rows = c.execute("SELECT order_id,sku,quantity,status FROM orders ORDER BY created_at DESC LIMIT 15").fetchall()
    if not rows:
        await update.message.reply_text("Заказов пока нет.")
        return
    await update.message.reply_text("Последние заказы:\n" + "\n".join(
        f"{r['order_id']} | {r['sku']} x{r['quantity']} | {r['status']}" for r in rows))


@access_required
@admin_only
async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as c:
        stock_count = c.execute("SELECT COALESCE(SUM(quantity),0) n FROM stock").fetchone()["n"]
        orders = c.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
        paid_count = c.execute("SELECT COUNT(*) n FROM orders WHERE status IN ('paid','completed')").fetchone()["n"]
        done = c.execute("SELECT COUNT(*) n FROM orders WHERE status='completed'").fetchone()["n"]
    await update.message.reply_text(
        f"bzzplayerok: online\nОстаток единиц: {stock_count}\nЗаказов всего: {orders}\n"
        f"Оплачено: {paid_count}\nЗакрыто: {done}")


def main():
    if not BOT_TOKEN:
        raise SystemExit("Укажи BOT_TOKEN в переменных окружения.")
    if not ADMIN_IDS and OWNER_ID == 0:
        raise SystemExit("Укажи OWNER_ID или ADMIN_IDS.")
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    handlers = [
        ("start", start), ("buy", buy), ("plan", plan), ("help", help_cmd),
        ("add", add_stock), ("stock", stock), ("order", new_order),
        ("paid", paid), ("complete", complete), ("cancel", cancel),
        ("sales", sales), ("status", status)
    ]
    for command, handler in handlers:
        app.add_handler(CommandHandler(command, handler))
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment))
    log.info("bzzplayerok starting")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
