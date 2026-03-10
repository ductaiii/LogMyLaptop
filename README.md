# LogMyDesktop Telegram Tracker

## Demo

## What This Project Does

This script monitors active windows on your Windows desktop and sends activity updates and screenshotso a Telegram bot.

## Quick Start

1. Create a Telegram bot using `@BotFather`.
2. Copy the bot token from BotFather.
3. Open Telegram and message `Get My ID Bot | @GetMyIdBot` to get your `CHAT_ID`.
4. In this project folder, copy `.env.example` to `.env`.
5. Edit `.env` and set your real values:

```env
TOKEN=your_bot_token_here
CHAT_ID=your_chat_id_here
```

1. Install dependencies:

```powershell
pip install requests pygetwindow pyautogui mss python-dotenv
```

1. Run the tracker:

```powershell
python .\tracker.py
```

## Commands

- `/start`: Start confirmation flow and monitoring.
- `/stop`: Stop monitoring.
- `/clear`: Clear local log and bot messages tracked by the script.

## Auto Start On Windows

Run this command to configure startup:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_startup_task.ps1
```

Notes:

- If Scheduled Task creation is blocked by permissions, the setup script automatically creates a Startup-folder fallback.
- To use Scheduled Task directly, run PowerShell as Administrator.

## Files

- `tracker.py`: Main bot + desktop tracking logic.
- `setup_startup_task.ps1`: Startup setup helper (Scheduled Task with fallback).
- `.env.example`: Environment variable template.
- `activity.log`: Local activity log file.
