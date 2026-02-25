#!/usr/bin/env python3
"""
Bootstrap: nalashtuvannya seredovyshcha ta zapusk bota.
Potribno: Python 3.8+
"""
import subprocess
import sys
import os
import platform
import shutil
import logging

MIN_PYTHON = (3, 8)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
VENV_DIR = os.path.join(SCRIPT_DIR, "venv")
REQUIREMENTS = os.path.join(SCRIPT_DIR, "requirements.txt")
MAIN_PY = os.path.join(SCRIPT_DIR, "main.py")
ENV_FILE = os.path.join(SCRIPT_DIR, ".env")
ENV_EXAMPLE = os.path.join(SCRIPT_DIR, ".env.example")
LOG_FILE = os.path.join(SCRIPT_DIR, "bot.log")

IS_WINDOWS = platform.system() == "Windows"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("bootstrap")


def get_venv_python():
    if IS_WINDOWS:
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python3")


def check_python_version():
    if sys.version_info < MIN_PYTHON:
        log.error(
            f"Потрібно Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+, "
            f"Встановлено {sys.version_info.major}.{sys.version_info.minor}"
        )
        log.error("Завантажіть: https://www.python.org/downloads/")
        sys.exit(1)
    log.info(f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")


def create_venv():
    if os.path.exists(get_venv_python()):
        return False
    log.info("Створення віртуального середовища...")
    try:
        subprocess.check_call([sys.executable, "-m", "venv", VENV_DIR])
        log.info("Віртуальне середовище створено.")
        return True
    except subprocess.CalledProcessError as e:
        log.error(f"Не вдалося створити venv: {e}")
        sys.exit(1)


def install_dependencies(force=False):
    marker = os.path.join(VENV_DIR, ".deps_installed")
    if not force and os.path.exists(marker):
        return

    log.info("Встановлення залежностей (включно з ffmpeg)...")
    python = get_venv_python()

    try:
        subprocess.check_call(
            [python, "-m", "pip", "install", "--upgrade", "pip"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass

    try:
        subprocess.check_call([python, "-m", "pip", "install", "-r", REQUIREMENTS])
        with open(marker, "w") as f:
            f.write("ок")
        log.info("Залежності встановлено (ffmpeg включено).")
    except subprocess.CalledProcessError as e:
        log.error(f"Не вдалося встановити залежності: {e}")
        sys.exit(1)


def ensure_env_file():
    if not os.path.exists(ENV_FILE):
        if os.path.exists(ENV_EXAMPLE):
            shutil.copy(ENV_EXAMPLE, ENV_FILE)
            log.info("Взято .env з шаблону. Відредагуйте його!")
        else:
            log.error("Файли .env та .env.example не знайдені.")
            sys.exit(1)


def run_bot():
    python = get_venv_python()
    log.info("Запуск бота...")
    print("=" * 50)
    try:
        return subprocess.call([python, MAIN_PY], cwd=SCRIPT_DIR)
    except KeyboardInterrupt:
        log.info("Зупинено користувачем.")
        return 0


def main():
    os.chdir(SCRIPT_DIR)

    print("=" * 50)
    print("  BU Voice Notifier -- налаштовано")
    print("=" * 50)

    check_python_version()
    ensure_env_file()
    is_new_venv = create_venv()
    install_dependencies(force=is_new_venv)

    print("=" * 50)
    print("  Налаштування завершено")
    print("=" * 50)

    while True:
        exit_code = run_bot()
        if exit_code == 0:
            break
        log.error(f"Bot завершено з кодом {exit_code}. Перезапуск через 3 сек...")
        import time
        time.sleep(3)


if __name__ == "__main__":
    main()
