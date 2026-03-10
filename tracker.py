import requests
import time
import threading
import pygetwindow as gw
from datetime import datetime
import pyautogui  # for taking screenshots (fallback)
import mss  # better multi-monitor capture
import os
import sys
import msvcrt
from dotenv import load_dotenv

# list message IDs that bot has sent, for /clear deletion
sent_ids = []

# load .env file if present (create one with TOKEN and CHAT_ID)
load_dotenv()


# --- YOUR CONFIGURATION ---
# Values are read from environment variables or .env
TOKEN = os.getenv("TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
TIME_OUT = 600  # Confirmation timeout (seconds). 600s = 10 minutes
LOG_INTERVAL = 120  # How often to send an activity report (seconds)
SCREENSHOT_INTERVAL = 120  # How often to take a periodic screenshot (seconds)
LOG_FILE = "activity.log"   # Local file that stores activity events
REQUEST_TIMEOUT = 20  # HTTP timeout for Telegram API requests (seconds)
MAX_BACKOFF = 30  # Max retry backoff when network errors occur (seconds)
LOCK_FILE = "tracker.lock"


def send_msg(text, reply_markup=None):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": text}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    except Exception as e:
        log_to_file(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] send_msg error: {e}")
        return {}
    try:
        data = r.json()
        # track id immediately if called synchronously
        if data.get("result") and data["result"].get("message_id"):
            sent_ids.append(data["result"]["message_id"])
        return data
    except Exception as e:
        log_to_file(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] send_msg json parse error: {e}")
        return {}

# helper to run a function in a background thread so network I/O
# doesn't block the main tracking loop.


def async_send(func, *args, **kwargs):
    try:
        threading.Thread(target=func, args=args,
                         kwargs=kwargs, daemon=True).start()
    except Exception as e:
        log_to_file(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] async_send error: {e}")


def send_document(file_path, caption=None):
    """Upload a file as document to avoid Telegram's photo compression."""
    url = f"https://api.telegram.org/bot{TOKEN}/sendDocument"
    data = {"chat_id": CHAT_ID}
    if caption:
        data["caption"] = caption
    try:
        with open(file_path, "rb") as f:
            files = {"document": f}
            r = requests.post(url, data=data, files=files,
                              timeout=REQUEST_TIMEOUT)
    except Exception as e:
        log_to_file(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] send_document error: {e}")
        return {}
    try:
        data = r.json()
        if data.get("result") and data["result"].get("message_id"):
            sent_ids.append(data["result"]["message_id"])
        return data
    except Exception as e:
        log_to_file(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] send_document json parse error: {e}")
        return {}


# for backward compatibility we keep send_photo but it's rarely used now
send_photo = send_document


def take_screenshot(path="screenshot.png"):
    """Capture full virtual screen (all monitors) and save to a file.

    `mss.sct.shot` sometimes returns only a single monitor on Windows.
    Instead we explicitly grab `sct.monitors[0]`, which represents the
    bounding rectangle of the entire desktop area.
    """
    try:
        with mss.mss() as sct:
            # monitors[0] is the virtual full-screen region
            monitor = sct.monitors[0]
            sct_img = sct.grab(monitor)
            # save using mss.tools so format and size are correct
            mss.tools.to_png(sct_img.rgb, sct_img.size, output=path)
    except Exception:
        # fallback to pyautogui if mss fails for any reason
        img = pyautogui.screenshot()
        img.save(path)
    return path


def log_to_file(line: str):
    """Append a line to the local log file."""
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def ensure_single_instance():
    """Allow only one tracker process per workspace on Windows."""
    lock_path = os.path.join(os.getcwd(), LOCK_FILE)
    lock_handle = open(lock_path, "a+")
    try:
        msvcrt.locking(lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        log_to_file(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] another tracker instance detected, exiting")
        print("Another tracker instance is already running. Exiting.")
        sys.exit(0)
    return lock_handle


def get_updates(offset=None, polling_timeout=10):
    """Fetch Telegram updates with timeout and lightweight error reporting."""
    url = f"https://api.telegram.org/bot{TOKEN}/getUpdates"
    params = {"timeout": polling_timeout}
    if offset is not None:
        params["offset"] = offset
    r = requests.get(url, params=params, timeout=polling_timeout + 10)
    return r.json()


if not TOKEN or not CHAT_ID:
    raise RuntimeError(
        "Missing TOKEN/CHAT_ID. Set env vars or .env before running tracker.py")


LOCK_HANDLE = ensure_single_instance()


# bot state
running = False  # monitoring mode vs command-only idle mode
update_offset = None

# inline keyboards
confirm_user_keyboard = {
    "inline_keyboard": [
        [{"text": "Yes, this is me. Do not monitor.",
            "callback_data": "confirm-yes"}],
        [{"text": "No, this is not me. Start monitoring.", "callback_data": "confirm-no"}]
    ]
}
stop_keyboard = {
    "inline_keyboard": [
        [{"text": "Stop", "callback_data": "stop-yes"}],
        [{"text": "No", "callback_data": "stop-no"}]
    ]
}


def start_tracking():
    global update_offset, running
    # 1) Send startup alert and wait for user confirmation.
    async_send(send_msg, "💻 The computer just started. Are you using it? (No monitoring if there is no response within 10 minutes.)",
               confirm_user_keyboard)
    is_me = False
    got_response = False
    start_time = time.time()
    backoff = 1
    while time.time() - start_time < TIME_OUT:
        try:
            res = get_updates(offset=update_offset, polling_timeout=5)
            if res.get("result"):
                last_update = res["result"][-1]
                if "callback_query" in last_update:
                    data = last_update["callback_query"]["data"]
                    update_id = last_update["update_id"]
                    if data == "confirm-yes":
                        got_response = True
                        is_me = True
                        async_send(
                            send_msg, "✅ Confirmed. Monitoring mode is disabled.")
                    elif data == "confirm-no":
                        got_response = True
                        # Only enable monitoring when user confirms this is not them.
                        async_send(
                            send_msg, "🚨 Unrecognized user confirmed. Monitoring started.")
                        shot = take_screenshot()
                        async_send(send_document, shot, "📷 Initial screenshot")
                        running = True
                    update_offset = update_id + 1
                    break
            backoff = 1
        except Exception as e:
            log_to_file(
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] start_tracking getUpdates error: {e}")
            time.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF)
            continue
        time.sleep(0.5)
    # Only report timeout when there was truly no response.
    if is_me:
        running = False
    elif not got_response:
        # Time expired with no response, stay idle and do not monitor.
        async_send(
            send_msg, "⏳ No response after 10 minutes. Bot stays idle and does not monitor.")
        running = False


# Start confirmation flow immediately when script starts.
start_tracking()

# Tracking buffers
last_window = ""
last_window_handle = None  # remember hwnd to detect same-title windows
activity_log = []
last_send_time = time.time()
last_screenshot_time = time.time()
poll_error_backoff = 1

log_to_file(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] tracker booted")

while True:
    try:
        # Read new messages without blocking the tracking loop.
        try:
            msgs = get_updates(offset=update_offset, polling_timeout=10)
            if msgs.get("result"):
                for u in msgs["result"]:
                    update_offset = u["update_id"] + 1
                    # Handle text commands.
                    if "message" in u and "text" in u["message"]:
                        text = u["message"]["text"].strip().lower()
                        if text == "/stop":
                            if running:
                                running = False
                                activity_log.clear()  # clear pending report lines
                                async_send(send_msg, "🛑 Monitoring stopped.")
                            else:
                                async_send(send_msg, "Tracker is not running.")
                        elif text == "/clear":
                            # Clear local logs and previously sent bot messages.
                            activity_log.clear()
                            try:
                                open(LOG_FILE, "w").close()
                            except Exception:
                                pass
                            # Call deleteMessage for each tracked sent message id.
                            for mid in list(sent_ids):
                                try:
                                    requests.get(
                                        f"https://api.telegram.org/bot{TOKEN}/deleteMessage?chat_id={CHAT_ID}&message_id={mid}", timeout=REQUEST_TIMEOUT)
                                except Exception as e:
                                    log_to_file(
                                        f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] deleteMessage error (mid={mid}): {e}")
                            sent_ids.clear()
                            async_send(
                                send_msg, "🗑️ Cleared local logs and bot messages.")
                        elif text == "/start":
                            if not running:
                                async_send(
                                    send_msg, "💡 /start received. Beginning confirmation and monitoring flow.")
                                start_tracking()
                            else:
                                async_send(
                                    send_msg, "Tracker is already running.")
                    # Handle inline keyboard callbacks.
                    if "callback_query" in u:
                        data = u["callback_query"]["data"]
                        if data == "stop-yes":
                            async_send(send_msg, "🛑 Monitoring stopped.")
                            running = False
                        elif data == "stop-no":
                            async_send(send_msg, "Monitoring continues.")
                        # Startup confirmation is handled by start_tracking().
            poll_error_backoff = 1
        except Exception as e:
            log_to_file(
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] polling getUpdates error: {e}")
            time.sleep(poll_error_backoff)
            poll_error_backoff = min(poll_error_backoff * 2, MAX_BACKOFF)
            continue

        if running:
            # Get currently active window title.
            active_window = gw.getActiveWindow()
            if active_window is not None:
                window_title = active_window.title
                hwnd = active_window._hWnd if hasattr(
                    active_window, '_hWnd') else None

                # record change if either handle changed or title changed
                changed = False
                if hwnd is not None:
                    if hwnd != last_window_handle:
                        changed = True
                elif window_title != last_window:
                    changed = True

                if changed and window_title.strip() != "":
                    timestamp = datetime.now().strftime("%H:%M:%S")
                    log_line = f"[{timestamp}] Active window: {window_title}"
                    activity_log.append(log_line)
                    log_to_file(log_line)
                    # Send instant update to Telegram.
                    async_send(send_msg, log_line)
                    # Optionally send a screenshot for quick context.
                    shot = take_screenshot()
                    async_send(send_document, shot,
                               f"📷 Screen when opening '{window_title}'")
                    last_window = window_title
                    last_window_handle = hwnd

            # Send report every LOG_INTERVAL.
            if time.time() - last_send_time > LOG_INTERVAL:
                if activity_log:
                    report = "📝 **Activity report:**\n\n" + \
                        "\n".join(activity_log)
                    async_send(send_msg, report)
                    activity_log.clear()  # reset report buffer
                last_send_time = time.time()

            # Send periodic screenshot.
            if time.time() - last_screenshot_time > SCREENSHOT_INTERVAL:
                shot = take_screenshot()
                async_send(send_document, shot, "📷 Periodic screenshot")
                last_screenshot_time = time.time()

    except Exception as e:
        # Report unexpected errors and keep loop alive.
        log_to_file(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] main loop error: {e}")
        try:
            async_send(send_msg, f"⚠️ Main loop error: {e}")
        except Exception:
            pass

    # Frequent scan interval for faster active-window detection.
    time.sleep(0.5)
