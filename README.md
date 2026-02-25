# BU Voice Notifier Bot

Telegram-bot для голосових оповіщень в ПВНЗ "Буковинський університет"

## Як запустити

### Windows
1. Відредагуйте `.env` (token i admin ID)
2. Покладіть аудіо файли оголошень в папку `announcements/` якщо вони є.
3. Zapusty `run.bat`

### Linux
1. Відредагуйте `.env`
2. Покладіть аудіо файли оголошень в папку `announcements/` якщо вони є.
3. `chmod +x run.sh && ./run.sh`

## Структура

```
BU_VoiceNotifier/
  main.py            - bot
  bootstrap.py       - автоналаштування
  run.bat            - зупуск (Windows)
  run.sh             - зупуск (Linux)
  .env               - token, admin id
  .env.example       - шаблон (token, admin id)
  requirements.txt   - залежності
  announcements/     - Готові аудіо файли оголошень (назва = кнопка)
  voices/            - Збережені голосові
  allowed.json       - Білий список користувачів які можуть вмикати оголошення
```

## Команди бота

- `/start` - Головне меню
- `/help` - Допомога
- `/stop` - Зупинити відтворення
- `/reload` - Оновити список оголошень
- `/id` - твій Telegram ID
- `/allow ID` - Додати користувача (admin)
- `/deny ID` - Видалити користувача (admin)
- `/list` - Список id користувачів в кого є доступ (admin)

## Оголошення

Покладіть аудіо-файли (wav, mp3, ogg, m4a, flac, aac...) в папку `announcements/`.
Назва файлу = Текст кнопки в боті.

## Голосові повідомлення

Надішліть голосове в бота - воно збережеться з іменем:
`Ім’я_ID_дата_час.wav` в папці `voices/`.
Перед відтворенням бот запитає дозволу