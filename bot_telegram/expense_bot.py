# expense_bot.py
import os
import asyncio
import csv
import datetime
import sqlite3
from io import BytesIO, StringIO
from typing import Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes, CallbackQueryHandler

# ---------- CONFIG ----------
# ---------- CONFIG ----------
import os # Assicurati che 'os' sia importato all'inizio

# Leggiamo il token dalle variabili d'ambiente di Railway
BOT_TOKEN = os.environ.get("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("Errore: BOT_TOKEN non è impostato nelle variabili d'ambiente.")

# Leggiamo l'ID utente autorizzato dalle variabili d'ambiente
try:
    ALLOWED_USER_ID = int(os.environ.get("ALLOWED_USER_ID"))
except (TypeError, ValueError):
    # Se non impostato o non valido, permetti a tutti (o gestisci come preferisci)
    print("Attenzione: ALLOWED_USER_ID non impostato. Il bot sarà pubblico.")
    ALLOWED_USER_ID = None

# Percorso del DB sul volume persistente di Railway
# /data è la cartella standard per i volumi su Railway
DB_PATH = "/data/expenses.db"

PREDEFINED_CATEGORIES = [
    "Caffè", "Spesa", "Trasporti", "Ristorante", "Intrattenimento",
    "Abbigliamento", "Bollette", "Casa", "Salute", "Altro"
]
# ---------------------------
# ---------------------------

# ---------- DB helpers ----------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        amount REAL NOT NULL,
        category TEXT NOT NULL,
        note TEXT,
        date TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    conn.commit()
    conn.close()

def db_execute(query, params=(), fetch=False):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(query, params)
    if fetch:
        rows = c.fetchall()
        conn.close()
        return rows
    conn.commit()
    conn.close()

# ---------- Auth helper ----------
async def check_auth(update: Update):
    if ALLOWED_USER_ID is None:
        return True
    uid = update.effective_user.id if update.effective_user else None
    if uid != ALLOWED_USER_ID:
        try:
            if update.message:
                await update.message.reply_text("⚠️ Accesso non autorizzato.")
            elif update.callback_query:
                await update.callback_query.answer("Accesso non autorizzato.", show_alert=True)
        except:
            pass
        return False
    return True

# ---------- Business logic ----------
def parse_add_args(text: str):
    parts = text.strip().split()
    if len(parts) < 2:
        return None
    if parts[0].startswith('/add'):
        parts = parts[1:]
    try:
        amount = float(parts[0].replace(',', '.'))
    except:
        return None
    date = None
    if len(parts) >= 3:
        last = parts[-1]
        try:
            datetime.datetime.strptime(last, "%Y-%m-%d")
            date = last
            body = parts[1:-1]
        except:
            body = parts[1:]
    else:
        body = parts[1:]
    if not body:
        category = "Altro"
        note = ""
    else:
        category = body[0]
        note = " ".join(body[1:]) if len(body) > 1 else ""
    if date is None:
        date = datetime.date.today().isoformat()
    return {"amount": amount, "category": category, "note": note, "date": date}

async def add_expense_record(amount: float, category: str, note: str, date: str):
    now = datetime.datetime.utcnow().isoformat()
    await asyncio.to_thread(db_execute,
        "INSERT INTO expenses (amount, category, note, date, created_at) VALUES (?, ?, ?, ?, ?)",
        (amount, category, note, date, now)
    )

async def get_expenses_between(start_date: str, end_date: str):
    rows = await asyncio.to_thread(db_execute,
        "SELECT id, amount, category, note, date FROM expenses WHERE date BETWEEN ? AND ? ORDER BY date ASC",
        (start_date, end_date),
        True
    )
    return rows

async def get_month_summary(year: int, month: int):
    start = datetime.date(year, month, 1)
    if month == 12:
        end = datetime.date(year+1, 1, 1) - datetime.timedelta(days=1)
    else:
        end = datetime.date(year, month+1, 1) - datetime.timedelta(days=1)
    rows = await get_expenses_between(start.isoformat(), end.isoformat())
    total = sum(r[1] for r in rows)
    by_cat = {}
    for r in rows:
        by_cat[r[2]] = by_cat.get(r[2], 0.0) + r[1]
    return {"total": total, "by_cat": by_cat, "rows": rows, "start": start, "end": end}

# ---------- Plot helpers ----------
def create_month_plot(rows, year: int, month: int) -> BytesIO:
    import calendar
    _, days_in_month = calendar.monthrange(year, month)
    day_totals = [0.0] * (days_in_month + 1)
    for r in rows:
        try:
            d = datetime.datetime.strptime(r[4], "%Y-%m-%d").day
            day_totals[d] += r[1]
        except:
            continue
    days = list(range(1, days_in_month + 1))
    totals = [day_totals[d] for d in days]
    plt.figure(figsize=(10,4))
    plt.plot(days, totals, marker='o')
    plt.title(f"Andamento spese - {datetime.date(year, month, 1).strftime('%B %Y')}")
    plt.xlabel("Giorno del mese")
    plt.ylabel("€ spesi")
    plt.grid(True)
    plt.tight_layout()
    buf = BytesIO()
    plt.savefig(buf, format="png")
    plt.close()
    buf.seek(0)
    return buf

async def graph_pie_month_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    today = datetime.date.today()
    summary = await get_month_summary(today.year, today.month)
    by_cat = summary["by_cat"]
    if not by_cat:
        await update.message.reply_text("Nessuna spesa da mostrare per questo mese (grafico a torta).")
        return
    labels = list(by_cat.keys())
    sizes = list(by_cat.values())
    plt.figure(figsize=(6,6))
    plt.pie(sizes, labels=labels, autopct='%1.1f%%', startangle=90)
    plt.title(f"Spese per categoria - {today.strftime('%B %Y')}")
    plt.tight_layout()
    buf = BytesIO()
    plt.savefig(buf, format="png")
    plt.close()
    buf.seek(0)
    buf.name = f"spese_torta_{today.year}_{today.month:02d}.png"
    await update.message.reply_photo(photo=buf)

# ---------- Bot handlers ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    text = (
        "Ciao! 👋 Sono il tuo bot per tracciare le spese.\n\n"
        "Usa /add per aggiungere spese. Esempi:\n"
        "/add 3.50 Caffè\n"
        "/add 12.40 Spesa pane e latte\n"
        "/add 9.50 Taxi 2025-10-01\n\n"
        "Comandi utili:\n"
        "/today - spese di oggi\n"
        "/week - spese settimana corrente\n"
        "/month - riepilogo mese corrente\n"
        "/year - riepilogo anno corrente\n"
        "/categories - totale per categoria (mese corrente)\n"
        "/all_categories - mostra tutte le categorie (predefinite + usate)\n"
        "/graph_month - grafico linea mese corrente\n"
        "/graph_pie_month - grafico torta mese corrente\n"
        "/export - esporta CSV\n"
        "/delete <id> - cancella la spesa con id\n"
        "/getid - mostra il tuo Telegram user id\n"
        "/help - aiuto\n"
    )
    await update.message.reply_text(text)

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    await start(update, context)

async def add_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    parsed = parse_add_args(update.message.text or "")
    if not parsed:
        await update.message.reply_text(
            "Formato errato. Usa: `/add importo Categoria [note] [YYYY-MM-DD]`\n"
            "Esempio: `/add 3.50 Caffè`"
        )
        return
    await add_expense_record(parsed["amount"], parsed["category"], parsed["note"], parsed["date"])
    await update.message.reply_text(f"✅ Spesa aggiunta: {parsed['amount']:.2f} € — {parsed['category']} ({parsed['date']})\n{parsed['note']}")

async def today_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    today = datetime.date.today().isoformat()
    rows = await get_expenses_between(today, today)
    if not rows:
        await update.message.reply_text("Nessuna spesa registrata per oggi.")
        return
    total = sum(r[1] for r in rows)
    lines = [f"{r[0]} — {r[1]:.2f} € — {r[2]} — {r[3]}" for r in rows]
    await update.message.reply_text(f"Spese di oggi — Totale: {total:.2f} €\n\n" + "\n".join(lines))

async def week_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    today = datetime.date.today()
    start = today - datetime.timedelta(days=today.weekday())
    end = start + datetime.timedelta(days=6)
    rows = await get_expenses_between(start.isoformat(), end.isoformat())
    if not rows:
        await update.message.reply_text(f"Nessuna spesa per la settimana {start.isoformat()} - {end.isoformat()}.")
        return
    total = sum(r[1] for r in rows)
    by_cat = {}
    for r in rows:
        by_cat[r[2]] = by_cat.get(r[2], 0.0) + r[1]
    lines = [f"{cat}: {amt:.2f} €" for cat, amt in sorted(by_cat.items(), key=lambda x: -x[1])]
    await update.message.reply_text(f"Riepilogo settimana ({start.isoformat()} — {end.isoformat()}) — Totale: {total:.2f} €\n\n" + "\n".join(lines))

async def month_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    today = datetime.date.today()
    summary = await get_month_summary(today.year, today.month)
    if summary["total"] == 0:
        await update.message.reply_text("Nessuna spesa registrata per questo mese.")
        return
    lines = [f"{cat}: {amt:.2f} €" for cat, amt in summary["by_cat"].items()]
    await update.message.reply_text(f"Riepilogo {today.strftime('%B %Y')} — Totale: {summary['total']:.2f} €\n\n" + "\n".join(lines))

async def year_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    today = datetime.date.today()
    start = datetime.date(today.year,1,1)
    end = datetime.date(today.year,12,31)
    rows = await get_expenses_between(start.isoformat(), end.isoformat())
    if not rows:
        await update.message.reply_text(f"Nessuna spesa registrata per l'anno {today.year}.")
        return
    total = sum(r[1] for r in rows)
    by_cat = {}
    for r in rows:
        by_cat[r[2]] = by_cat.get(r[2], 0.0) + r[1]
    lines = [f"{cat}: {amt:.2f} €" for cat, amt in sorted(by_cat.items(), key=lambda x: -x[1])]
    await update.message.reply_text(f"Riepilogo anno {today.year} — Totale: {total:.2f} €\n\n" + "\n".join(lines))

async def categories_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    today = datetime.date.today()
    summary = await get_month_summary(today.year, today.month)
    if not summary["by_cat"]:
        await update.message.reply_text("Nessuna categoria per questo mese.")
        return
    lines = [f"{cat}: {amt:.2f} €" for cat, amt in sorted(summary["by_cat"].items(), key=lambda x: -x[1])]
    await update.message.reply_text("Spese per categoria (mese corrente):\n\n" + "\n".join(lines))

async def all_categories_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    rows = await asyncio.to_thread(db_execute, "SELECT DISTINCT category FROM expenses", (), True)
    used = sorted([r[0] for r in rows if r[0]])
    text_lines = ["Categorie predefinite:"]
    text_lines += [f"- {c}" for c in PREDEFINED_CATEGORIES]
    text_lines.append("\nCategorie già usate nel DB:")
    text_lines += [f"- {c}" for c in used] if used else ["- (nessuna)"]
    await update.message.reply_text("\n".join(text_lines))

async def graph_month_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    today = datetime.date.today()
    summary = await get_month_summary(today.year, today.month)
    if not summary["rows"]:
        await update.message.reply_text("Nessuna spesa da mostrare per questo mese.")
        return
    buf = await asyncio.to_thread(create_month_plot, summary["rows"], today.year, today.month)
    buf.name = f"spese_{today.year}_{today.month:02d}.png"
    await update.message.reply_photo(photo=buf)

async def export_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    rows = await asyncio.to_thread(db_execute, "SELECT id, amount, category, note, date, created_at FROM expenses ORDER BY date ASC", (), True)
    if not rows:
        await update.message.reply_text("Nessuna spesa da esportare.")
        return
    sio = StringIO()
    writer = csv.writer(sio)
    writer.writerow(["id", "amount", "category", "note", "date", "created_at"])
    for r in rows:
        writer.writerow(r)
    sio.seek(0)
    bio = BytesIO(sio.read().encode('utf-8'))
    bio.name = "expenses_export.csv"
    await update.message.reply_document(document=bio)

async def delete_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await check_auth(update):
        return
    args = context.args
    if not args:
        await update.message.reply_text("Usa /delete <id> per cancellare una spesa.")
        return
    try:
        eid = int(args[0])
    except:
        await update.message.reply_text("ID non valido.")
        return
    kb = InlineKeyboardMarkup.from_row([
        InlineKeyboardButton("Conferma", callback_data=f"del_confirm:{eid}"),
        InlineKeyboardButton("Annulla", callback_data="del_cancel")
    ])
    await update.message.reply_text(f"Confermi di voler cancellare la spesa id={eid}?", reply_markup=kb)

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.callback_query and not await check_auth(update):
        return
    query = update.callback_query
    await query.answer()
    data = query.data
    if data.startswith("del_confirm:"):
        eid = int(data.split(":")[1])
        await asyncio.to_thread(db_execute, "DELETE FROM expenses WHERE id = ?", (eid,))
        await query.edit_message_text(f"Spesa id={eid} cancellata ✅")
    elif data == "del_cancel":
        await query.edit_message_text("Cancellazione annullata.")

async def getid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id if update.effective_user else None
    await update.message.reply_text(f"Il tuo Telegram user id è: `{uid}`")

# ---------- Main ----------
def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    # Comandi principali
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("add", add_cmd))
    app.add_handler(CommandHandler("today", today_cmd))
    app.add_handler(CommandHandler("week", week_cmd))
    app.add_handler(CommandHandler("month", month_cmd))
    app.add_handler(CommandHandler("year", year_cmd))
    app.add_handler(CommandHandler("categories", categories_cmd))
    app.add_handler(CommandHandler("all_categories", all_categories_cmd))
    app.add_handler(CommandHandler("graph_month", graph_month_cmd))
    app.add_handler(CommandHandler("graph_pie_month", graph_pie_month_cmd))
    app.add_handler(CommandHandler("export", export_cmd))
    app.add_handler(CommandHandler("delete", delete_cmd))
    app.add_handler(CommandHandler("getid", getid_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))

    print("Bot avviato. Ctrl+C per fermare.")
    app.run_polling()

if __name__ == "__main__":
    main()
