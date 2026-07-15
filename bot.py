import asyncio
import os
import re
from pathlib import Path
from datetime import datetime, timedelta

from playwright.async_api import async_playwright
from telegram import ReplyKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


BOT_TOKEN  = os.getenv("BOT_TOKEN",  "8617160728:AAECscUTSIQsbslNBFT7CRldJyzI0x1KTvM")
USERNAME   = os.getenv("USERNAME",   "25013161")
PASSWORD   = os.getenv("PASSWORD",   "jhgp9286")
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "20"))
BOOKED_SCREENSHOT_DIR = Path(
    os.getenv(
        "BOOKED_SCREENSHOT_DIR",
        Path(__file__).resolve().parent / "booked_screenshots",
    )
)

user_data_store   = {}
monitoring_status = {}
monitoring_tasks  = {}
# Tracks whether we're waiting for a yes/no confirmation to cancel a booking
pending_cancel     = {}

EXAMS = ["VIVA", "Module", "REEP TEST", "LeetCode", "SA", "CIA I", "CIA II"]

# 2-hour slots (used by CIA I, CIA II, REEP TEST)
LONG_TIME_SLOTS = ["8-10", "10-12", "1-3", "3-5"]
# 1-hour slots (used by VIVA, Module, LeetCode, SA)
SHORT_TIME_SLOTS = ["8-9", "9-10", "10-11", "11-12", "1-2", "2-3", "3-4", "4-5"]
TIME_SLOTS = LONG_TIME_SLOTS + SHORT_TIME_SLOTS

# Exams that use the 2-hour slot grid
LONG_SLOT_EXAMS = {"REEP TEST", "CIA I", "CIA II"}

# ── What we type into the Session Time <input type="time"> ────────────────────
SESSION_MAP = {
    "8-9":   "08:00",
    "9-10":  "09:00",
    "10-11": "10:00",
    "11-12": "11:00",
    "8-10":  "08:00",
    "10-12": "10:00",
    "1-2":   "13:00",
    "2-3":   "14:00",
    "3-4":   "15:00",
    "4-5":   "16:00",
    "1-3":   "13:00",
    "3-5":   "15:00",
}

# ── Exact time text as it appears inside the card (from screenshots) ──────────
# Format: "Jun 10, 2026 · 8 a.m. - 8:59 a.m."
# We only match the time portion after the " · "
SITE_TIME_TEXT = {
    "8-9":   "8 a.m. - 8:59 a.m.",
    "9-10":  "9 a.m. - 9:59 a.m.",
    "10-11": "10 a.m. - 10:59 a.m.",
    "11-12": "11 a.m. - 11:59 a.m.",
    "8-10":  "8 a.m. - 9:59 a.m.",
    "10-12": "10 a.m. - 11:59 a.m.",
    "1-2":   "1 p.m. - 1:59 p.m.",
    "2-3":   "2 p.m. - 2:59 p.m.",
    "3-4":   "3 p.m. - 3:59 p.m.",
    "4-5":   "4 p.m. - 4:59 p.m.",
    "1-3":   "1 p.m. - 2:59 p.m.",
    "3-5":   "3 p.m. - 4:59 p.m.",
}

# ── Exam name as it appears in the card title ─────────────────────────────────
# User picks "Module" or "SA" — on the site both map to "Module/LeetCode/SA"
EXAM_TITLE_MAP = {
    "VIVA":      "VIVA",
    "Module":    "Module/LeetCode/SA",
    "LeetCode":  "Module/LeetCode/SA",
    "SA":        "Module/LeetCode/SA",
    "REEP TEST": "REEP TEST",
    "CIA I":     "CIA I",
    "CIA II":    "CIA II",
}

# What to search in the "Search by slot name" box
EXAM_SEARCH_MAP = {
    "VIVA":      "VIVA",
    "Module":    "Module",
    "SA":        "SA",
    "REEP TEST": "REEP TEST",
    "CIA I":     "CIA I",
    "CIA II":    "CIA II",
    "LeetCode":  "LeetCode",
}


def normalise_date(date_text):
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y.%m.%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_text, fmt)
        except ValueError:
            pass
    raise ValueError("Date must be DD-MM-YYYY, DD/MM/YYYY, YYYY.MM.DD, or YYYY-MM-DD")


def collapse_spaces(text):
    return re.sub(r"\s+", " ", text).strip()


def site_date_text(date_value):
    # e.g. "Jun 10, 2026"
    return f"{date_value.strftime('%b')} {date_value.day}, {date_value.year}"


def card_matches_selection(card_text, exam, selected_date, time_slot, venue):
    """
    Returns True only when ALL four conditions match:
      1. Card title contains the expected exam name
      2. Card date line contains the expected date
      3. Card date line contains the expected time text
      4. Card contains the expected venue
    """
    text = collapse_spaces(card_text)

    expected_title = EXAM_TITLE_MAP.get(exam, exam)
    expected_date  = site_date_text(selected_date)          # "Jun 10, 2026"
    expected_time  = SITE_TIME_TEXT.get(time_slot, "")      # "11 a.m. - 11:59 a.m."
    expected_venue = str(venue)

    # 1. Exam title — must appear at the start (first non-blank token)
    if expected_title.lower() not in text.lower():
        return False

    # 2. Date
    if expected_date not in text:
        return False

    # 3. Time  (the card has "Jun 10, 2026 · 11 a.m. - 11:59 a.m.")
    if expected_time and expected_time not in text:
        return False

    # 4. Venue
    if not re.search(rf"Venue:\s*{re.escape(expected_venue)}", text):
        return False

    return True


async def fill_exact_booking_date(page, date):
    booking_date = normalise_date(date)
    browser_date = booking_date.strftime("%Y-%m-%d")

    await (
        page.locator("label:has-text('From Date')")
        .locator("..")
        .locator("input")
        .fill(browser_date)
    )
    await (
        page.locator("label:has-text('To Date')")
        .locator("..")
        .locator("input")
        .fill(browser_date)
    )
    return booking_date


async def turn_monitoring_off(chat_id):
    monitoring_status[chat_id] = False
    monitoring_tasks.pop(chat_id, None)


async def take_and_send_screenshot(page, chat_id, context, caption, tag="booking"):
    """
    Takes a full-page screenshot WHILE the browser is still open,
    saves it to disk, and sends it to Telegram immediately.
    Must be called BEFORE browser.close().
    """
    BOOKED_SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    screenshot_file = (
        BOOKED_SCREENSHOT_DIR
        / f"{tag}_{chat_id}_{datetime.now():%Y%m%d_%H%M%S}.png"
    )

    # Wait for the page to fully settle after the triggering click
    try:
        await page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass

    # Short extra wait so any success toast / redirect finishes rendering
    await page.wait_for_timeout(1500)

    # Scroll to top so the confirmation is visible
    await page.evaluate("window.scrollTo(0, 0)")
    await page.wait_for_timeout(300)

    # Take the screenshot
    await page.screenshot(path=str(screenshot_file), full_page=True)
    print(f"Screenshot saved: {screenshot_file}")

    # Send to Telegram right away
    try:
        if not screenshot_file.exists() or screenshot_file.stat().st_size == 0:
            raise RuntimeError("Screenshot file is empty or missing.")

        with screenshot_file.open("rb") as photo:
            await context.bot.send_photo(
                chat_id=chat_id,
                photo=photo,
                caption=caption,
            )
        print("Screenshot sent to Telegram.")
    except Exception as e:
        print("Screenshot send error:", e)
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"{caption}\n(Screenshot could not be sent.)",
        )


BOOKING_URL = "https://learner.saveetha.in/academicevents/event-booking/"


async def safe_goto(page, url, attempts=3):
    """
    Navigates with a longer timeout and waits for 'domcontentloaded' instead
    of the default 'load' — some pages never fire 'load' (a background
    resource/analytics call that never finishes) which caused the
    30s 'Page.goto: Timeout exceeded' error. Retries a couple of times in
    case it's just a slow/flaky connection.
    """
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            return
        except Exception as e:
            last_error = e
            print(f"goto attempt {attempt}/{attempts} failed: {e}")
            await asyncio.sleep(2)
    raise last_error


async def login(page):
    # Auto-accept any native browser dialog (confirm()/alert()) that the site
    # might pop up on booking/cancel — without this, Playwright silently
    # dismisses such dialogs and the click looks like it "did nothing".
    page.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
    page.set_default_navigation_timeout(60000)
    page.set_default_timeout(30000)

    await safe_goto(page, BOOKING_URL)
    await page.fill("#id_username", "25013161")
    await page.fill("#id_password", "jhgp9286")
    await page.click("button[type='submit']")
    await page.wait_for_timeout(5000)


async def apply_filters(page, exam, date):
    """Navigates to the booking page and applies the exam/date/time filters.
    Returns the parsed selected_date."""
    await safe_goto(page, BOOKING_URL)
    try:
        await page.wait_for_load_state("networkidle", timeout=8000)
    except Exception:
        pass
    await page.wait_for_timeout(1500)

    # ── Event Term ────────────────────────────────────────────────────
    try:
        await page.select_option("select", label="25-26-EVENTDAY-04")
        await page.wait_for_timeout(1000)
    except Exception:
        print("Event Term not found / already selected")

    # ── From/To Date ─────────────────────────────────────────────────
    try:
        selected_date = await fill_exact_booking_date(page, date)
        await page.wait_for_timeout(500)
    except Exception as e:
        print("Date field error:", e)
        selected_date = normalise_date(date)

    # ── Event Title search ────────────────────────────────────────────
    search_term = EXAM_SEARCH_MAP.get(exam, exam)
    try:
        await page.fill("input[placeholder='Search by slot name']", search_term)
        await page.wait_for_timeout(500)
    except Exception:
        print("Event Title field not found")

    return selected_date


async def apply_time_filter(page, time_slot):
    try:
        if time_slot in SESSION_MAP:
            await page.locator("input[type='time']").fill(SESSION_MAP[time_slot])
            await page.wait_for_timeout(500)
    except Exception:
        print("Session Time field not found")


async def click_apply(page):
    try:
        await page.click("button:has-text('Apply')")
        await page.wait_for_timeout(2500)
        await page.click("button:has-text('Apply')")
        await page.wait_for_timeout(2000)
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await page.wait_for_timeout(500)
    except Exception:
        print("Apply button error")


async def book_slot_once(chat_id, context, date, time_slot, venue):
    """
    Attempts to book the slot once.
    Returns True if successfully booked, False if slot unavailable.
    As soon as the confirm click succeeds, a screenshot is taken and sent
    to Telegram immediately (while the browser is still open), and only
    afterwards does the browser close.
    """
    exam   = user_data_store[chat_id]["exam"]
    booked = False
    browser = None

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(headless=True)
            page    = await browser.new_page()

            await login(page)
            selected_date = await apply_filters(page, exam, date)
            await apply_time_filter(page, time_slot)
            await click_apply(page)

            # ── Scan cards ────────────────────────────────────────────────────
            cards = page.locator("div.card.shadow-sm.border-0.h-100")
            count = await cards.count()
            print(f"Total cards found: {count}")

            for i in range(count):
                card = cards.nth(i)
                try:
                    card_text = await card.inner_text()
                    print(f"Card {i}: {collapse_spaces(card_text)[:120]}")

                    if not card_matches_selection(card_text, exam, selected_date, time_slot, venue):
                        print("  → Skipped (no match)")
                        continue

                    print("  → MATCHED!")

                    if await card.locator("button:has-text('Book Now')").count() == 0:
                        print("  → No 'Book Now' button — slot full/closed")
                        continue

                    # Fill purpose
                    try:
                        await card.locator(
                            "input[placeholder='Purpose for attending']"
                        ).fill("Purpose for attending")
                    except Exception as e:
                        print("  Purpose field error:", e)

                    # ── Click Book Now — on this site this books the slot directly,
                    # there is no separate HTML "Confirm" button. Any native
                    # confirm()/alert() popup is auto-accepted by the dialog
                    # handler registered in login().
                    await card.locator("button:has-text('Book Now')").click()

                    # Let the booking request complete
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8000)
                    except Exception:
                        pass
                    await page.wait_for_timeout(2000)

                    booked = True
                    print("  ✅ Book Now clicked — treating as booked.")

                    # ── Screenshot + send happens RIGHT NOW, browser still open ──
                    await turn_monitoring_off(chat_id)
                    user_data_store[chat_id]["last_booking"] = {
                        "exam": exam, "date": date, "time": time_slot, "venue": venue,
                    }
                    await take_and_send_screenshot(
                        page, chat_id, context,
                        caption="✅ Slot booked successfully! Monitoring is now OFF.\n"
                                "Send /cancelbooking if you want to cancel this booking.",
                        tag="booked",
                    )
                    break

                except Exception as e:
                    print(f"  Card {i} processing error:", e)

            if not booked:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text="❌ The slot is unavailable. Monitoring is ON — will retry automatically.",
                )

        except Exception as e:
            print("book_slot_once fatal error:", e)
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ Error while trying to book: {e}",
            )

        finally:
            # Browser closes AFTER the screenshot has already been fully sent
            if browser:
                await browser.close()

    return booked


async def cancel_slot_once(chat_id, context):
    """
    Cancels the most recently booked slot for this chat (re-applies the same
    exam/date/time/venue filters, finds the matching card — which should now
    show a 'Cancel' style button instead of 'Book Now' — clicks it, confirms
    the cancellation, then takes and sends a screenshot immediately.

    NOTE: The exact cancel button text/flow was not present in the original
    booking code, so this tries a few common button labels
    ("Cancel Booking", "Cancel", "Cancel Slot"). If the real portal uses a
    different label, adjust CANCEL_BUTTON_TEXTS below.
    """
    booking = user_data_store.get(chat_id, {}).get("last_booking")
    if not booking:
        await context.bot.send_message(
            chat_id=chat_id,
            text="No recent booking found for this chat to cancel.",
        )
        return False

    exam, date, time_slot, venue = (
        booking["exam"], booking["date"], booking["time"], booking["venue"]
    )

    CANCEL_BUTTON_TEXTS = ["Cancel Booking", "Cancel Slot", "Cancel"]

    cancelled = False
    browser = None

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(headless=True)
            page    = await browser.new_page()

            await login(page)
            selected_date = await apply_filters(page, exam, date)
            await apply_time_filter(page, time_slot)
            await click_apply(page)

            cards = page.locator("div.card.shadow-sm.border-0.h-100")
            count = await cards.count()
            print(f"[cancel] Total cards found: {count}")

            for i in range(count):
                card = cards.nth(i)
                try:
                    card_text = await card.inner_text()
                    if not card_matches_selection(card_text, exam, selected_date, time_slot, venue):
                        continue

                    cancel_btn = None
                    for label in CANCEL_BUTTON_TEXTS:
                        btn = card.locator(f"button:has-text('{label}')")
                        if await btn.count() > 0:
                            cancel_btn = btn
                            break

                    if cancel_btn is None:
                        print("  → No cancel button found on this card")
                        continue

                    # Clicking cancel removes the booking directly on this site
                    # (native confirm()/alert() popups, if any, are auto-accepted
                    # by the dialog handler registered in login()).
                    await cancel_btn.click()
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8000)
                    except Exception:
                        pass
                    await page.wait_for_timeout(2000)

                    cancelled = True
                    print("  ✅ Booking cancelled!")

                    await take_and_send_screenshot(
                        page, chat_id, context,
                        caption="🚫 Booking cancelled successfully.",
                        tag="cancelled",
                    )
                    break

                except Exception as e:
                    print(f"  [cancel] Card {i} processing error:", e)

            if not cancelled:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text="⚠️ Could not find the booked slot to cancel (it may already be cancelled, "
                         "or the cancel button on the site has a different label — let me know and "
                         "I can adjust the selector).",
                )
            else:
                user_data_store[chat_id].pop("last_booking", None)

        except Exception as e:
            print("cancel_slot_once fatal error:", e)
            await context.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ Error while trying to cancel: {e}",
            )
        finally:
            if browser:
                await browser.close()

    return cancelled


async def monitor_slots(chat_id, context):
    while monitoring_status.get(chat_id, False):
        data = user_data_store.get(chat_id)

        if not data or not all(data.get(k) for k in ("exam", "date", "time", "venue")):
            await context.bot.send_message(
                chat_id=chat_id,
                text="Missing exam/date/time/venue. Use /start to set them again.",
            )
            await turn_monitoring_off(chat_id)
            return

        try:
            booked = await book_slot_once(
                chat_id, context,
                data["date"], data["time"], data["venue"],
            )
        except Exception as e:
            print("Monitor cycle error:", e)
            booked = False

        if booked:
            return  # monitoring already turned off inside book_slot_once

        await asyncio.sleep(POLL_SECONDS)


# ══════════════════════════════════════════════════════════════════════════════
#  Telegram handlers
# ══════════════════════════════════════════════════════════════════════════════

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    # Preserve last_booking (if any) across a fresh /start
    previous = user_data_store.get(chat_id, {})
    user_data_store[chat_id] = {
        "exam": None, "date": None, "time": None, "venue": None,
        "last_booking": previous.get("last_booking"),
    }
    pending_cancel[chat_id] = False

    keyboard = [["VIVA"], ["Module"], ["REEP TEST"], ["SA"], ["CIA I"], ["CIA II"]]
    await update.message.reply_text(
        "Select Exam",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    text    = update.message.text.strip()

    # ── Cancel-booking confirmation flow takes priority over anything else ─────
    if pending_cancel.get(chat_id):
        if text.lower() in ("yes, cancel", "yes", "yes cancel"):
            pending_cancel[chat_id] = False
            await update.message.reply_text("Cancelling your booking now...")
            await cancel_slot_once(chat_id, context)
        else:
            pending_cancel[chat_id] = False
            await update.message.reply_text("Cancellation aborted. Booking left as-is.")
        return

    if chat_id not in user_data_store:
        await update.message.reply_text("Use /start first.")
        return

    # ── Step 1: Exam ──────────────────────────────────────────────────────────
    if text in EXAMS:
        user_data_store[chat_id]["exam"] = text
        today    = datetime.today()
        keyboard = [[(today + timedelta(days=i)).strftime("%d-%m-%Y")] for i in range(7)]
        await update.message.reply_text(
            "Select Date",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
        )
        return

    # ── Step 2: Date ──────────────────────────────────────────────────────────
    try:
        normalise_date(text)
        user_data_store[chat_id]["date"] = text
        exam = user_data_store[chat_id]["exam"]

        # REEP TEST, CIA I, CIA II all use 2-hour slots
        if exam in LONG_SLOT_EXAMS:
            keyboard = [[slot] for slot in LONG_TIME_SLOTS]
        else:
            keyboard = [[slot] for slot in SHORT_TIME_SLOTS]

        await update.message.reply_text(
            "Select Time Slot",
            reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
        )
        return
    except ValueError:
        pass

    # ── Step 3: Time slot ─────────────────────────────────────────────────────
    if text in TIME_SLOTS:
        user_data_store[chat_id]["time"] = text
        exam = user_data_store[chat_id]["exam"]

        if exam == "VIVA":
            user_data_store[chat_id]["venue"] = "1611"
            await update.message.reply_text(
                "Venue set to 1611. Use /startmonitor to begin."
            )
        elif exam in ["CIA I", "CIA II"]:
            keyboard = [["1731"], ["1851"], ["1852"]]
            await update.message.reply_text(
                "Select Venue",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
            )
        elif exam == "REEP TEST":
            keyboard = [["1851"], ["1852"]]
            await update.message.reply_text(
                "Select Venue",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
            )
        else:
            keyboard = [["4731"], ["1731"]]
            await update.message.reply_text(
                "Select Venue",
                reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
            )
        return

    # ── Step 4: Venue ─────────────────────────────────────────────────────────
    if text in ["1611", "1731", "1851", "1852", "4731"]:
        user_data_store[chat_id]["venue"] = text
        await update.message.reply_text("Venue saved. Use /startmonitor to begin.")
        return

    await update.message.reply_text("Use /start to begin.")


async def show(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    data    = user_data_store.get(chat_id)
    if not data:
        await update.message.reply_text("No data. Use /start first.")
        return
    last_booking = data.get("last_booking")
    msg = (
        f"Exam:  {data.get('exam')}\n"
        f"Date:  {data.get('date')}\n"
        f"Time:  {data.get('time')}\n"
        f"Venue: {data.get('venue')}"
    )
    if last_booking:
        msg += (
            f"\n\nLast booked slot:\n"
            f"  Exam:  {last_booking['exam']}\n"
            f"  Date:  {last_booking['date']}\n"
            f"  Time:  {last_booking['time']}\n"
            f"  Venue: {last_booking['venue']}\n"
            f"(use /cancelbooking to cancel it)"
        )
    await update.message.reply_text(msg)


async def clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    monitoring_status[chat_id] = False
    task = monitoring_tasks.pop(chat_id, None)
    if task:
        task.cancel()
    user_data_store.pop(chat_id, None)
    pending_cancel.pop(chat_id, None)
    await update.message.reply_text("Booking data cleared.")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    state   = monitoring_status.get(chat_id, False)
    await update.message.reply_text("Monitoring: ON" if state else "Monitoring: OFF")


async def startmonitor(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    data    = user_data_store.get(chat_id)

    if not data or not all(data.get(k) for k in ("exam", "date", "time", "venue")):
        await update.message.reply_text("Please set exam, date, time, and venue first.")
        return

    if monitoring_status.get(chat_id, False):
        await update.message.reply_text("Monitoring is already running.")
        return

    monitoring_status[chat_id] = True
    monitoring_tasks[chat_id]  = asyncio.create_task(monitor_slots(chat_id, context))
    await update.message.reply_text(
        f"✅ Monitoring started! Checking every {POLL_SECONDS} seconds. "
        f"The slot will be booked and the screenshot sent immediately once found."
    )


async def stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    monitoring_status[chat_id] = False
    task = monitoring_tasks.pop(chat_id, None)
    if task:
        task.cancel()
    await update.message.reply_text("Monitoring stopped.")


async def cancelbooking(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    data    = user_data_store.get(chat_id, {})
    last_booking = data.get("last_booking")

    if not last_booking:
        await update.message.reply_text("No recent booking found for this chat to cancel.")
        return

    pending_cancel[chat_id] = True
    keyboard = [["Yes, cancel"], ["No"]]
    await update.message.reply_text(
        f"Cancel this booking?\n"
        f"Exam:  {last_booking['exam']}\n"
        f"Date:  {last_booking['date']}\n"
        f"Time:  {last_booking['time']}\n"
        f"Venue: {last_booking['venue']}\n\n"
        f"This cannot be undone.",
        reply_markup=ReplyKeyboardMarkup(keyboard, resize_keyboard=True),
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "/start        — select exam details\n"
        "/startmonitor — check repeatedly, book and screenshot immediately once found\n"
        "/stop         — stop monitoring\n"
        "/status       — show monitor status\n"
        "/show         — show selected details + last booking\n"
        "/cancelbooking— cancel the most recently booked slot (asks for confirmation)\n"
        "/clear        — clear all data"
    )


def main():
    if not BOT_TOKEN:
        raise RuntimeError("Set BOT_TOKEN before running.")
    if not USERNAME or not PASSWORD:
        raise RuntimeError("Set USERNAME and PASSWORD before running.")

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start",         start))
    app.add_handler(CommandHandler("show",          show))
    app.add_handler(CommandHandler("help",          help_command))
    app.add_handler(CommandHandler("clear",         clear))
    app.add_handler(CommandHandler("status",        status))
    app.add_handler(CommandHandler("startmonitor",  startmonitor))
    app.add_handler(CommandHandler("stop",          stop))
    app.add_handler(CommandHandler("cancelbooking", cancelbooking))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    print("Bot Started")
    app.run_polling()


if __name__ == "__main__":
    main()
