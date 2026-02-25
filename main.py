#!/usr/bin/env python3
"""
BU Voice Notifier Bot
Holosovi opovishennya dlya PVNZ "Bukovynskyi universytet"
Potribno: Python 3.8+
"""
import os
import sys
import json
import time
import traceback
import threading
import platform
import re
import hashlib
import logging
from datetime import datetime
from pathlib import Path

# === .env ===
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# === ffmpeg cherez imageio-ffmpeg ===
try:
    import imageio_ffmpeg
    _ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
    os.environ["PATH"] = str(Path(_ffmpeg_path).parent) + os.pathsep + os.environ.get("PATH", "")
except ImportError:
    _ffmpeg_path = None

from pydub import AudioSegment
if _ffmpeg_path:
    AudioSegment.converter = _ffmpeg_path

from pydub.utils import which as pydub_which
if not pydub_which("ffmpeg") and not _ffmpeg_path:
    print("[Помилка] ffmpeg не знайдено. pip install imageio-ffmpeg")
    sys.exit(1)

import telebot
from telebot.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
)
from telebot import types

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame
pygame.mixer.init(frequency=44100, size=-16, channels=2, buffer=1024)

# =============================================
#  KONFIGURATSIYA
# =============================================

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

if not TOKEN:
    print("[Помилка] BOT_TOKEN ne vstanovleno v .env")
    sys.exit(1)
if not ADMIN_ID:
    print("[Помилка] ADMIN_ID ne vstanovleno v .env")
    sys.exit(1)

SCRIPT_DIR = Path(__file__).parent
WHITELIST_FILE = SCRIPT_DIR / "allowed.json"
VOICE_DIR = SCRIPT_DIR / "voices"
ANNOUNCE_DIR = SCRIPT_DIR / "announcements"
LOG_FILE = SCRIPT_DIR / "bot.log"
SUPPORTED_AUDIO = {".ogg", ".oga", ".mp3", ".wav", ".m4a", ".flac", ".aac", ".wma", ".opus"}

VOICE_DIR.mkdir(exist_ok=True)
ANNOUNCE_DIR.mkdir(exist_ok=True)

# === Lohuvannya ===
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("bot")

# =============================================
#  BOT
# =============================================

bot = telebot.TeleBot(TOKEN, parse_mode="HTML")
playback_lock = threading.Lock()
is_playing = False

# =============================================
#  REYESTR FAYLIV (korotki ID dlya callback_data)
#
#  Telegram obmezhye callback_data do 64 bayt.
#  Povni shlyakhy/nazvy ne vmishchayutsya.
#  Rishennya: korotkyy hash faylu -> povnyy shlyakh.
# =============================================

_file_registry = {}       # {short_id: Path}
_file_registry_lock = threading.Lock()


def file_id(filepath):
    """Zgeneruvaty korotkyy 8-symvolnyy ID dlya faylu."""
    return hashlib.md5(str(filepath).encode()).hexdigest()[:8]


def register_file(filepath):
    """Zareyestruvaty fayl i povernuty yoho korotkyy ID."""
    fid = file_id(filepath)
    with _file_registry_lock:
        _file_registry[fid] = Path(filepath)
    return fid


def get_file_by_id(fid):
    """Otrymaty shlyakh za korotkim ID."""
    with _file_registry_lock:
        return _file_registry.get(fid)


# =============================================
#  KESH OHOLOSHEN
# =============================================

_cached_announcements = []
_cache_lock = threading.Lock()

# Aktyvni chaty -- dlya avto-onovlennya klaviatury
_active_chats = set()
_active_chats_lock = threading.Lock()


def track_chat(chat_id):
    """Zapamyataty chat dlya avto-onovlennya klaviatury."""
    with _active_chats_lock:
        _active_chats.add(chat_id)


def get_active_chats():
    with _active_chats_lock:
        return set(_active_chats)


def scan_all_audio():
    files = []
    for folder in (ANNOUNCE_DIR, VOICE_DIR):
        if not folder.exists():
            continue
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() in SUPPORTED_AUDIO and ".prepared." not in f.name:
                files.append(f)
    return files


def refresh_announcements():
    global _cached_announcements
    files = scan_all_audio()
    for f in files:
        register_file(f)
    with _cache_lock:
        _cached_announcements = files
    return files


def get_announcements():
    with _cache_lock:
        return list(_cached_announcements)


def push_keyboard_to_all():
    """Nadislaty onovlenu klaviaturu vsim aktyvnym chatam."""
    markup = build_main_keyboard()
    for chat_id in get_active_chats():
        try:
            bot.send_message(
                chat_id,
                "Список оголошень оновлено.",
                reply_markup=markup,
                disable_notification=True,
            )
        except Exception as e:
            log.warning(f"[PUSH] chat={chat_id}: {e}")


def folder_watcher():
    prev_state = set()
    while True:
        try:
            current = set()
            for folder in (ANNOUNCE_DIR, VOICE_DIR):
                if folder.exists():
                    for f in folder.iterdir():
                        if f.suffix.lower() in SUPPORTED_AUDIO and ".prepared." not in f.name:
                            current.add((str(f), f.stat().st_mtime))

            if current != prev_state:
                changed = bool(prev_state)  # ne pushyty pry pershomu skani
                if prev_state:
                    old_names = {Path(p).name for p, _ in prev_state}
                    new_names = {Path(p).name for p, _ in current}
                    added = new_names - old_names
                    removed = old_names - new_names
                    if added:
                        log.info(f"[WATCHER] Novi fayly: {', '.join(sorted(added))}")
                    if removed:
                        log.info(f"[WATCHER] Vydaleni: {', '.join(sorted(removed))}")
                refresh_announcements()
                if changed:
                    push_keyboard_to_all()
                prev_state = current
        except Exception as e:
            log.error(f"[WATCHER] Помилка: {e}")
        time.sleep(5)


# =============================================
#  WHITELIST
# =============================================

def load_whitelist():
    if not WHITELIST_FILE.exists():
        save_whitelist({ADMIN_ID})
    try:
        with open(WHITELIST_FILE, "r") as f:
            return set(json.load(f))
    except (json.JSONDecodeError, ValueError):
        save_whitelist({ADMIN_ID})
        return {ADMIN_ID}


def save_whitelist(data):
    try:
        with open(WHITELIST_FILE, "w") as f:
            json.dump(list(data), f)
    except Exception as e:
        log.error(f"[WHITELIST] Zberigannya: {e}")


ALLOWED_USERS = load_whitelist()


def is_allowed(user_id):
    return user_id in ALLOWED_USERS


# =============================================
#  SPOVISHCHENNYA
# =============================================

def notify_admin(text, silent=False):
    try:
        bot.send_message(ADMIN_ID, text, parse_mode="HTML", disable_notification=silent)
    except Exception as e:
        log.error(f"[NOTIFY] Admin: {e}")


def notify_all_except(exclude_id, text):
    for uid in ALLOWED_USERS:
        if uid == exclude_id:
            continue
        try:
            bot.send_message(uid, text, parse_mode="HTML")
        except Exception as e:
            log.warning(f"[NOTIFY] uid={uid}: {e}")


def get_user_display(user):
    name = user.first_name or ""
    if user.last_name:
        name += f" {user.last_name}"
    return name.strip() or f"ID {user.id}"


# =============================================
#  AUDIO
# =============================================

def convert_to_wav(input_path, output_path=None):
    if output_path is None:
        output_path = str(input_path).rsplit(".", 1)[0] + ".wav"

    ext = Path(input_path).suffix.lower().lstrip(".")
    log.info(f"[CONVERT] {Path(input_path).name} (ext={ext}, size={os.path.getsize(input_path)}b)")

    # Yavna vidpovidnist rozshyrennya -> format dlya pydub/ffmpeg
    FORMAT_MAP = {
        "ogg": "ogg",
        "oga": "ogg",
        "opus": "ogg",
        "mp3": "mp3",
        "wav": "wav",
        "m4a": "m4a",
        "aac": "aac",
        "flac": "flac",
        "wma": "asf",     # WMA = ASF konteyner
    }

    attempts = []

    # Sproba 1: yavnyy format z tablytsi
    fmt = FORMAT_MAP.get(ext)
    if fmt:
        attempts.append(("explicit", fmt))

    # Sproba 2: avto-vyznachennya pydub
    attempts.append(("auto", None))

    # Sproba 3: raw ffmpeg konvertatsiya (dlya problemnykh fayliv)
    attempts.append(("ffmpeg_raw", None))

    for method, fmt in attempts:
        try:
            if method == "ffmpeg_raw":
                # Pryamyy vyklyk ffmpeg cherez subprocess
                import subprocess
                ffmpeg_bin = AudioSegment.converter or "ffmpeg"
                cmd = [
                    ffmpeg_bin, "-y", "-i", str(input_path),
                    "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2",
                    str(output_path),
                ]
                result = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=60,
                )
                if result.returncode == 0 and os.path.isfile(output_path):
                    fsize = os.path.getsize(output_path)
                    log.info(f"[CONVERT] OK (ffmpeg_raw) -> {Path(output_path).name} ({fsize}b)")
                    return output_path
                else:
                    log.warning(f"[CONVERT] ffmpeg_raw failed: {result.stderr[:200]}")
                    continue
            elif fmt:
                audio = AudioSegment.from_file(str(input_path), format=fmt)
            else:
                audio = AudioSegment.from_file(str(input_path))

            audio.export(output_path, format="wav", parameters=["-acodec", "pcm_s16le"])
            fsize = os.path.getsize(output_path)
            log.info(f"[CONVERT] OK ({method}, fmt={fmt}) -> {Path(output_path).name} ({fsize}b)")
            return output_path

        except Exception as e:
            log.warning(f"[CONVERT] {method} (fmt={fmt}) failed: {e}")
            continue

    log.error(f"[CONVERT] FAIL: vsi sproby vycherpano dlya {Path(input_path).name}")
    return None


def play_audio(wav_path, chat_id=None):
    global is_playing

    if not os.path.isfile(wav_path):
        log.error(f"[PLAY] Fayl ne isnuye: {wav_path}")
        if chat_id:
            safe_send(chat_id, "Файл не знайдено.")
        return False

    if not playback_lock.acquire(blocking=False):
        log.warning("[PLAY] Vidkhyleno: inshyy zvuk hraye")
        if chat_id:
            safe_send(chat_id, "Інший звук ще відтворюється. Зачекай.")
        return False

    try:
        is_playing = True
        fname = Path(wav_path).name
        fsize = os.path.getsize(wav_path)
        log.info(f"[PLAY] Start: {fname} ({fsize} bytes)")

        pygame.mixer.music.load(str(wav_path))
        pygame.mixer.music.play()

        if chat_id:
            safe_send(chat_id, f"Відтворення: {fname}")

        while pygame.mixer.music.get_busy() and is_playing:
            time.sleep(0.2)

        if chat_id:
            safe_send(chat_id, "Відтворення завершено.")
        log.info(f"[PLAY] Done: {fname}")
        return True
    except Exception as e:
        log.error(f"[PLAY] FAIL: {e}\n{traceback.format_exc()}")
        if chat_id:
            safe_send(chat_id, f"Помилка відтворення: {e}")
        return False
    finally:
        is_playing = False
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass
        playback_lock.release()


def stop_playback():
    global is_playing
    is_playing = False
    try:
        pygame.mixer.music.stop()
        pygame.mixer.music.unload()
    except Exception:
        pass


# =============================================
#  PIDHOTOVKA OHOLOSHENNYA
# =============================================

def get_announcement_name(filepath):
    """Nazva dlya knopky -- povne imya faylu z rozshyrenniam."""
    return Path(filepath).name


def prepare_announcement(filepath):
    filepath = Path(filepath)
    if filepath.suffix.lower() == ".wav":
        return str(filepath)
    wav_path = filepath.with_suffix(".prepared.wav")
    if wav_path.exists():
        return str(wav_path)
    return convert_to_wav(str(filepath), str(wav_path))


# =============================================
#  BEZPECHNI VIDPOVIDI
# =============================================

def safe_reply(message, text, **kwargs):
    for attempt in range(3):
        try:
            return bot.reply_to(message, text, **kwargs)
        except telebot.apihelper.ApiTelegramException as e:
            err = str(e)
            if "retry after" in err.lower():
                wait = 5
                m = re.search(r"retry after (\d+)", err)
                if m:
                    wait = int(m.group(1))
                log.warning(f"[API] Rate limit, chekayemo {wait}s")
                time.sleep(wait)
            else:
                log.warning(f"[API] safe_reply ({attempt+1}/3): {err}")
                log.debug(f"[API] text={text[:100]}, kwargs_keys={list(kwargs.keys())}")
                time.sleep(2)
        except Exception as e:
            log.warning(f"[API] safe_reply ({attempt+1}/3) network: {e}")
            time.sleep(2)
    return None


def safe_send(chat_id, text, **kwargs):
    for attempt in range(3):
        try:
            return bot.send_message(chat_id, text, **kwargs)
        except telebot.apihelper.ApiTelegramException as e:
            err = str(e)
            if "retry after" in err.lower():
                wait = 5
                m = re.search(r"retry after (\d+)", err)
                if m:
                    wait = int(m.group(1))
                log.warning(f"[API] Rate limit, chekayemo {wait}s")
                time.sleep(wait)
            elif "BUTTON_DATA_INVALID" in err:
                # Loguvaty detali dlya diaghnostyky
                markup = kwargs.get("reply_markup")
                cb_data = "?"
                if markup:
                    try:
                        for row in markup.keyboard:
                            for btn in row:
                                if hasattr(btn, "callback_data") and btn.callback_data:
                                    cb_data = f"'{btn.callback_data}' ({len(btn.callback_data.encode('utf-8'))}b)"
                    except Exception:
                        pass
                log.error(f"[API] BUTTON_DATA_INVALID! callback_data={cb_data}")
                return None  # Ne retryty -- data ne zminytsya
            else:
                log.warning(f"[API] safe_send ({attempt+1}/3): {err}")
                time.sleep(2)
        except Exception as e:
            log.warning(f"[API] safe_send ({attempt+1}/3) network: {e}")
            time.sleep(2)
    return None


# =============================================
#  KLAVIATURA
# =============================================

def build_main_keyboard():
    markup = ReplyKeyboardMarkup(resize_keyboard=True)
    announcements = get_announcements()
    buttons = [KeyboardButton(get_announcement_name(f)) for f in announcements]
    for i in range(0, len(buttons), 2):
        markup.add(*buttons[i:i+2])
    if not buttons:
        markup.add(KeyboardButton("/help"))
    return markup


# =============================================
#  KOMANDY
# =============================================

@bot.message_handler(commands=["start"])
def cmd_start(message):
    uid = message.from_user.id
    uname = get_user_display(message.from_user)
    log.info(f"[CMD] /start vid {uname} ({uid})")

    if not is_allowed(uid):
        try:
            username = f"@{message.from_user.username}" if message.from_user.username else "---"
            link = f"<a href='tg://user?id={uid}'>{uname}</a>"
            markup = InlineKeyboardMarkup()
            markup.add(
                InlineKeyboardButton("Дозволити", callback_data=f"alow:{uid}"),
                InlineKeyboardButton("Ігнорувати", callback_data="ign"),
            )
            bot.send_message(
                ADMIN_ID,
                f"Новий користувач:\n{link}\n{username}\nID: <code>{uid}</code>",
                reply_markup=markup, parse_mode="HTML",
            )
        except Exception as e:
            log.warning(f"[CMD] /start notify admin: {e}")
        safe_reply(message, "У тебе немає доступу. Запит надіслано адміністратору.")
        return

    safe_send(message.chat.id, "Обери шаблон або запиши голосове:",
              reply_markup=build_main_keyboard())
    track_chat(message.chat.id)


@bot.message_handler(commands=["allow"])
def cmd_allow(message):
    if message.from_user.id != ADMIN_ID:
        safe_reply(message, "Тільки адміністратор.")
        return
    try:
        parts = message.text.strip().split()
        if len(parts) != 2:
            raise ValueError("/allow <user_id>")
        new_id = int(parts[1])
        ALLOWED_USERS.add(new_id)
        save_whitelist(ALLOWED_USERS)
        safe_reply(message, f"Користувач {new_id} доданий.")
        log.info(f"[ADMIN] Dodav {new_id}")
        try:
            bot.send_message(new_id, "Тебе додано до списку. Надішли /start")
        except Exception:
            pass
    except Exception as e:
        safe_reply(message, f"Помилка: {e}")


@bot.message_handler(commands=["deny"])
def cmd_deny(message):
    if message.from_user.id != ADMIN_ID:
        safe_reply(message, "Тільки адміністратор.")
        return
    try:
        parts = message.text.strip().split()
        if len(parts) != 2:
            raise ValueError("/deny <user_id>")
        del_id = int(parts[1])
        if del_id == ADMIN_ID:
            safe_reply(message, "Неможливо видалити адміністратора.")
            return
        ALLOWED_USERS.discard(del_id)
        save_whitelist(ALLOWED_USERS)
        safe_reply(message, f"Користувач {del_id} видалений.")
        log.info(f"[ADMIN] Vydalyv {del_id}")
    except Exception as e:
        safe_reply(message, f"Помилка: {e}")


@bot.message_handler(commands=["list"])
def cmd_list(message):
    if message.from_user.id != ADMIN_ID:
        return
    ids = "\n".join(str(uid) for uid in sorted(ALLOWED_USERS))
    safe_reply(message, f"Дозволені користувачі:\n<code>{ids}</code>")


@bot.message_handler(commands=["id"])
def cmd_id(message):
    safe_reply(message, f"Твій ID: <code>{message.from_user.id}</code>")


@bot.message_handler(commands=["stop"])
def cmd_stop(message):
    if message.from_user.id != ADMIN_ID:
        return
    if pygame.mixer.music.get_busy():
        stop_playback()
        safe_reply(message, "Відтворення зупинено.")
        log.info("[CMD] /stop -- zupyneno")
    else:
        safe_reply(message, "Нічого не відтворюється.")


@bot.message_handler(commands=["reload"])
def cmd_reload(message):
    if not is_allowed(message.from_user.id):
        return
    track_chat(message.chat.id)
    refresh_announcements()
    count = len(get_announcements())
    safe_send(message.chat.id, f"Оновлено. Оголошень: {count}",
              reply_markup=build_main_keyboard())
    log.info(f"[CMD] /reload -- {count} oholoshen")


@bot.message_handler(commands=["help"])
def cmd_help(message):
    ann = get_announcements()
    text = (
        f"Доступно оголошень: {len(ann)}\n\n"
        "/start - Головне меню\n"
        "/stop - Зупинити відтворення\n"
        "/reload - Оновити список\n"
        "/id - Твій Telegram ID\n"
    )
    if message.from_user.id == ADMIN_ID:
        text += (
            "\nАдмін:\n"
            "/allow ID - Додати користувача\n"
            "/deny ID - Видалити користувача\n"
            "/list - Список дозволених\n"
        )
    safe_reply(message, text)


# =============================================
#  CALLBACKY
# =============================================

@bot.callback_query_handler(func=lambda c: c.data.startswith("alow:") or c.data == "ign")
def handle_admin_approval(call):
    if call.from_user.id != ADMIN_ID:
        bot.answer_callback_query(call.id, "Тільки адміністратор.")
        return
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass

    if call.data.startswith("alow:"):
        try:
            new_id = int(call.data.split(":")[1])
            ALLOWED_USERS.add(new_id)
            save_whitelist(ALLOWED_USERS)
            safe_send(ADMIN_ID, f"Користувач <code>{new_id}</code> доданий.")
            log.info(f"[ADMIN] Zatverdyv {new_id}")
            try:
                bot.send_message(new_id, "Тебе додано до списку. Надішли /start")
            except Exception:
                pass
        except Exception as e:
            safe_send(ADMIN_ID, f"Помилка: {e}")
    else:
        safe_send(ADMIN_ID, "Проігноровано.")


@bot.callback_query_handler(func=lambda c: c.data.startswith("pa:"))
def handle_announce_confirm(call):
    """pa:FILEID -- play announcement."""
    uid = call.from_user.id
    if not is_allowed(uid):
        bot.answer_callback_query(call.id, "Немає доступу.")
        return
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass

    fid = call.data.split(":", 1)[1]
    filepath = get_file_by_id(fid)

    if not filepath or not filepath.exists():
        log.warning(f"[CALLBACK] pa: fid={fid} не знайдено v reyestri")
        safe_send(call.message.chat.id, "Файл не знайдено. Спробуй /reload")
        return

    wav_path = prepare_announcement(filepath)
    if not wav_path:
        safe_send(call.message.chat.id, "Помилка конвертації. Дивись bot.log")
        return

    uname = get_user_display(call.from_user)
    fname = get_announcement_name(filepath)
    log.info(f"[ANNOUNCE] '{fname}' vid {uname} ({uid})")

    notify_all_except(uid, f"{uname} запустив(-ла) оголошення: <b>{fname}</b>")
    if uid != ADMIN_ID:
        notify_admin(f"{uname} запустив(-ла): <b>{fname}</b>")

    chat_id = call.message.chat.id
    threading.Thread(target=play_audio, args=(wav_path, chat_id), daemon=True).start()


@bot.callback_query_handler(func=lambda c: c.data.startswith("pv:"))
def handle_voice_confirm(call):
    """pv:FILEID -- play voice."""
    uid = call.from_user.id
    if not is_allowed(uid):
        bot.answer_callback_query(call.id, "Немає доступу.")
        return
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass

    fid = call.data.split(":", 1)[1]
    filepath = get_file_by_id(fid)

    if not filepath or not filepath.exists():
        log.warning(f"[CALLBACK] pv: fid={fid} не знайдено")
        safe_send(call.message.chat.id, "Файл не знайдено.")
        return

    # Dlya holosovoho -- shlyakh mozhe buty vzhe wav
    wav_path = prepare_announcement(filepath)
    if not wav_path:
        safe_send(call.message.chat.id, "Помилка конвертації.")
        return

    uname = get_user_display(call.from_user)
    log.info(f"[VOICE PLAY] vid {uname} ({uid}), file={filepath.name}")

    notify_all_except(uid, f"{uname} запустив(-ла) голосове оповіщення.")
    if uid != ADMIN_ID:
        notify_admin(f"{uname}: голосове оповіщення")

    chat_id = call.message.chat.id
    threading.Thread(target=play_audio, args=(wav_path, chat_id), daemon=True).start()


@bot.callback_query_handler(func=lambda c: c.data == "no")
def handle_cancel(call):
    try:
        bot.delete_message(call.message.chat.id, call.message.message_id)
    except Exception:
        pass
    safe_send(call.message.chat.id, "Скасовано.")


# =============================================
#  TEKST (knopky)
# =============================================

@bot.message_handler(func=lambda m: m.text and not m.text.startswith("/"))
def handle_text(message):
    uid = message.from_user.id
    if not is_allowed(uid):
        safe_reply(message, "Немає доступу.")
        return

    track_chat(message.chat.id)
    text = message.text.strip()
    uname = get_user_display(message.from_user)

    # Shukaty v keshi po povnomu imeni faylu
    for f in get_announcements():
        if f.name == text:
            fid = register_file(f)
            cb = f"pa:{fid}"
            log.info(f"[TEXT] '{text}' vid {uname} ({uid}), fid={fid}, cb={cb} ({len(cb)}b)")
            markup = InlineKeyboardMarkup()
            markup.add(
                InlineKeyboardButton("Так", callback_data=cb),
                InlineKeyboardButton("Ні", callback_data="no"),
            )
            safe_send(message.chat.id,
                      f"Запустити <b>{text}</b>?",
                      reply_markup=markup, parse_mode="HTML")
            return

    # Mozhlyvo onovyvsya
    refresh_announcements()
    for f in get_announcements():
        if f.name == text:
            fid = register_file(f)
            cb = f"pa:{fid}"
            log.info(f"[TEXT] '{text}' vid {uname} ({uid}), fid={fid} (pisla refresh)")
            markup = InlineKeyboardMarkup()
            markup.add(
                InlineKeyboardButton("Так", callback_data=cb),
                InlineKeyboardButton("Ні", callback_data="no"),
            )
            safe_send(message.chat.id,
                      f"Запустити <b>{text}</b>?",
                      reply_markup=markup, parse_mode="HTML")
            return

    log.info(f"[TEXT] Nevidoma: '{text}' vid {uname} ({uid})")
    safe_reply(message, "Невідома команда. /help")


# =============================================
#  HOLOSOVI
# =============================================

@bot.message_handler(content_types=["voice", "audio"])
def handle_voice(message):
    uid = message.from_user.id
    if not is_allowed(uid):
        safe_reply(message, "Немає доступу.")
        return

    track_chat(message.chat.id)
    uname = get_user_display(message.from_user)

    try:
        if message.voice:
            file_id_tg = message.voice.file_id
            ext = ".oga"
            log.info(f"[VOICE] Holosove vid {uname} ({uid}), file_id={file_id_tg[:16]}...")
        elif message.audio:
            file_id_tg = message.audio.file_id
            mime = message.audio.mime_type or ""
            ext_map = {"mp3": ".mp3", "ogg": ".ogg", "wav": ".wav", "m4a": ".m4a", "mp4": ".m4a"}
            ext = ".oga"
            for key, val in ext_map.items():
                if key in mime:
                    ext = val
                    break
            log.info(f"[VOICE] Audio vid {uname} ({uid}), mime={mime}, ext={ext}")
        else:
            safe_reply(message, "Непідтримуваний формат.")
            return

        file_info = bot.get_file(file_id_tg)
        downloaded = bot.download_file(file_info.file_path)
        log.info(f"[VOICE] Zavantazheno {len(downloaded)} bytes")

        safe_name = re.sub(r'[^\w\-]', '_', uname)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        base_name = f"{safe_name}_{uid}_{timestamp}"

        orig_path = VOICE_DIR / f"{base_name}{ext}"
        wav_path = VOICE_DIR / f"{base_name}.wav"

        with open(orig_path, "wb") as f:
            f.write(downloaded)
        log.info(f"[VOICE] Zberzheno: {orig_path.name}")

        converted = convert_to_wav(str(orig_path), str(wav_path))
        if not converted:
            safe_reply(message, "Помилка конвертації. Дивись bot.log")
            return

        try:
            orig_path.unlink()
        except Exception:
            pass

        fid = register_file(wav_path)
        refresh_announcements()

        log.info(f"[VOICE] Hotovo: {wav_path.name}, fid={fid}")

        if uid != ADMIN_ID:
            notify_admin(f"Голосове від {uname} ({uid}): <code>{wav_path.name}</code>", silent=True)

        cb = f"pv:{fid}"
        log.debug(f"[VOICE] callback_data='{cb}' ({len(cb)}b)")

        markup = InlineKeyboardMarkup()
        markup.add(
            InlineKeyboardButton("Відтворити", callback_data=cb),
            InlineKeyboardButton("Ні", callback_data="no"),
        )
        safe_reply(message,
                   f"Збережено: <code>{wav_path.name}</code>\nДодано до списку оголошень.\nВідтворити зараз?",
                   reply_markup=markup, parse_mode="HTML")

    except Exception as e:
        log.error(f"[VOICE] FAIL: {traceback.format_exc()}")
        safe_reply(message, f"Помилка: {e}")
        notify_admin(f"Помилка голосового:\n<pre>{e}</pre>")


# =============================================
#  ZAPUSK
# =============================================

def setup_commands():
    try:
        bot.set_my_commands([
            types.BotCommand("start", "Головне меню"),
            types.BotCommand("help", "Допомога"),
            types.BotCommand("stop", "Зупинити звук"),
            types.BotCommand("reload", "Оновити список"),
            types.BotCommand("id", "Мій ID"),
            types.BotCommand("allow", "Додати (адмін)"),
            types.BotCommand("deny", "Видалити (адмін)"),
            types.BotCommand("list", "Список (адмін)"),
        ])
    except Exception as e:
        log.warning(f"[INIT] Komandy: {e}")


def main():
    log.info("[INIT] ===== BOT START =====")
    log.info(f"[INIT] OS: {platform.system()} {platform.release()}")
    log.info(f"[INIT] Python: {sys.version}")
    log.info(f"[INIT] ffmpeg: {_ffmpeg_path or 'system PATH'}")
    log.info(f"[INIT] ANNOUNCE_DIR: {ANNOUNCE_DIR}")
    log.info(f"[INIT] VOICE_DIR: {VOICE_DIR}")

    setup_commands()
    refresh_announcements()

    ann_count = len(get_announcements())
    wl_count = len(ALLOWED_USERS)

    log.info(f"[INIT] Oholoshen: {ann_count}, Korystuvachiv: {wl_count}")

    # Spysok zareyestrovanykh fayliv
    for f in get_announcements():
        fid = file_id(f)
        log.info(f"[INIT]   {fid} -> {f.name}")

    notify_admin(
        f"Бот запущено.\n"
        f"ОС: {platform.system()} {platform.release()}\n"
        f"Оголошень: {ann_count}\n"
        f"Користувачів: {wl_count}",
        silent=True,
    )

    threading.Thread(target=folder_watcher, daemon=True).start()
    log.info("[INIT] Folder watcher OK")
    log.info("[INIT] Polling...")

    try:
        bot.infinity_polling(
            timeout=30, long_polling_timeout=30,
            allowed_updates=["message", "callback_query"],
            logger_level=0,
        )
    except KeyboardInterrupt:
        log.info("[EXIT] Ctrl+C")
        notify_admin("Бот зупинено.", silent=True)
    except Exception as e:
        log.error(f"[EXIT] Krytychna: {traceback.format_exc()}")
        notify_admin(f"Критична помилка:\n<pre>{e}</pre>")
        sys.exit(1)
    finally:
        pygame.mixer.quit()
        log.info("[EXIT] ===== BOT STOP =====")


if __name__ == "__main__":
    main()
