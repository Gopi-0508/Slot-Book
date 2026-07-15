# Saveetha Event Booking Bot

A Python-based Telegram bot that automatically monitors and books available event slots on the **Saveetha Learner Portal** using **Playwright**.

## Features

* 🤖 Telegram bot interface
* 🔐 Automatic login to the Saveetha Learner Portal
* 📅 Select exam, date, time slot, and venue
* 🔄 Continuous slot monitoring
* ✅ Automatic booking when a matching slot becomes available
* 📸 Automatically captures and sends a booking confirmation screenshot
* ❌ Cancel previously booked slots
* 📊 View monitoring status and selected booking details
* ⚙️ Configurable polling interval

## Supported Exams

* VIVA
* Module
* REEP TEST
* LeetCode
* SA
* CIA I
* CIA II

## Technologies Used

* Python 3
* Playwright
* python-telegram-bot
* asyncio

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/<your-username>/saveetha-booking-bot.git
cd saveetha-booking-bot
```

### 2. Create a virtual environment

**Windows**

```bash
python -m venv venv
venv\Scripts\activate
```

**Linux / macOS**

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Install Playwright browsers

```bash
playwright install
```

### 5. Configure environment variables

Create a `.env` file in the project directory.

```env
BOT_TOKEN=YOUR_TELEGRAM_BOT_TOKEN
USERNAME=YOUR_SAVEETHA_USERNAME
PASSWORD=YOUR_SAVEETHA_PASSWORD
POLL_SECONDS=20
```

## Running the Bot

```bash
python bot.py
```

## Telegram Commands

| Command          | Description                            |
| ---------------- | -------------------------------------- |
| `/start`         | Start the booking setup                |
| `/startmonitor`  | Begin monitoring and automatic booking |
| `/stop`          | Stop monitoring                        |
| `/status`        | View monitoring status                 |
| `/show`          | Display current booking details        |
| `/cancelbooking` | Cancel the last booked slot            |
| `/clear`         | Clear stored booking information       |
| `/help`          | Show available commands                |

## Project Structure

```text
saveetha-booking-bot/
│
├── bot.py
├── requirements.txt
├── README.md
├── .gitignore
├── .env
├── booked_screenshots/
└── LICENSE
```

## How It Works

1. Start the bot using `/start`.
2. Select the exam.
3. Select the date.
4. Select the preferred time slot.
5. Select the venue.
6. Run `/startmonitor`.
7. The bot continuously checks for an available slot.
8. When a matching slot becomes available:

   * It books the slot automatically.
   * Captures a screenshot.
   * Sends the screenshot to Telegram.
   * Stops monitoring automatically.

## Configuration

| Variable       | Description                    |
| -------------- | ------------------------------ |
| `BOT_TOKEN`    | Telegram Bot Token             |
| `USERNAME`     | Saveetha portal username       |
| `PASSWORD`     | Saveetha portal password       |
| `POLL_SECONDS` | Monitoring interval in seconds |

## Notes

* Keep your credentials in a `.env` file.
* Do **not** commit sensitive credentials or bot tokens to GitHub.
* The `booked_screenshots/` directory is intended for locally saved screenshots and is typically excluded from version control.

## Disclaimer

This project is intended for educational and personal automation purposes. Ensure that your use complies with the terms and policies of the Saveetha Learner Portal and your institution.

## License

This project is licensed under the MIT License.
