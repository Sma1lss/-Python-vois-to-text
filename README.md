# Vois_To_Text — локальный STT-сервер (Vosk / optional Whisper)

**Коротко:** локальный STT-сервис на Python.  
Принимает аудио и возвращает текст. Локальное IPC (TCP) для интеграции с любыми клиентами.

---

## Содержание
- [Требования](#требования)
- [Структура проекта](#структура-проекта)
- [Установка (Windows / Linux)](#установка-windows--linux)
- [Где положить модель Vosk](#где-положить-модель-vosк)
- [Переменные окружения и конфигурация](#переменные-окружения-и-конфигурация)
- [Запуск сервера](#запуск-сервера)
- [Конвертация аудио (ffmpeg)](#конвертация-аудио-ffmpeg)
- [Тестирование (клиенты)](#тестирование-клиенты)
- [Отладка и типичные ошибки](#отладка-и-типичные-ошибки)
- [Рекомендованные файлы в репозитории](#рекомендуемые-файлы-в-репозитории)
- [Советы по оформлению README в PyCharm](#советы-по-оформлению-readme-в-pycharm)

---

## Требования
- Python 3.10+ (рекомендую 3.10–3.11 для стабильности; у вас работал на 3.13 — ок тоже)
- virtualenv / venv
- pip
- Рекомендуемые пакеты (в `requirements.txt` ниже)
- Для Vosk: скачанная и распакованная модель Vosk (см. ниже)
- (Опционально) `faster-whisper` + модель (если есть GPU/ресурсы)

---

## Структура проекта (рекомендуемая)
```bash
Vois_To_Text/
├── Vois_To_Text.py # основной сервер (или stt_ipc_server.py)
├── ipc_test_client.py # python тест-клиент (см. примеры)
├── clients/
│ ├── IpcTestClient.java
│ └── IpcTestClient.cs
├── requirements.txt
├── README.md
├── .env # (опционально)
└── models/
└── vosk-model-ru-0.42 # сюда можно положить модель Vosk или в корень проектаоекта

```
---

## Установка (Windows / Linux)

1. Клонируйте репозиторий:
```bash
git clone <repo-url>
cd Vois_To_Text
```

2. Создайте виртуальное окружение и активируйте:

Windows (PowerShell):
```bash
  python -m venv .venv
# если PowerShell запрещает скрипты: запустите админом или:
  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
  . .\.venv\Scripts\Activate
```

Linux / macOS:
```bash
  python3 -m venv .venv
  source .venv/bin/activate
```

3. Установите зависимости:
```bash
  pip install -r requirements.txt
```
```requirements.txt``` (пример, помести в корень):
```PS: В проетке установлен только vosk```
```bash
  fastapi==0.95.2         # если нужен HTTP/ws UI (опционально)
  uvicorn[standard]==0.22.0
  vosk==0.3.45
  faster-whisper==0.8.0   # опционально, только если вы будете использовать Whisper
  aiofiles                # опционально
```


```Примечание: если вы не планируете использовать faster-whisper — можете не устанавливать его (оно тяжёлое).```

## Где положить модель Vosk

```Никогда не нужно ставить ничего на диск C: — можно хранить модели в папке проекта или на любом диске, например B:\Work_with_Vois\models\vosk-model-ru-0.42.```

Варианты:

 -  Положите модель в ./models/vosk-model-ru-0.42 и установите VOSK_MODEL_PATH=./models/vosk-model-ru-0.42.

-  Или укажите абсолютный путь B:\Work_with_Vois\vosk-model-ru-0.42.

-  В README и в настройках сервера указывайте путь через переменную окружения VOSK_MODEL_PATH — так не нужно менять код.

---

## Переменные окружения (рекомендуемые)

Можно создать ```.env ```в корне (и не пушить его в git).

```bash
  # .env
  VOSK_MODEL_PATH=B:\Work_with_Vois\vosk-model-ru-0.42
  IPC_HOST=127.0.0.1
  IPC_PORT=9000
  WHISPER_MODEL=...         # опционально
  WHISPER_DEVICE=cuda       # или cpu
  WHISPER_ALLOW_DOWNLOAD=0  # 1 — если разрешаете скачивать модели HF
```
В PowerShell:
```bash
$env:VOSK_MODEL_PATH = "B:\Work_with_Vois\vosk-model-ru-0.42"
```
В Linux:
```bash
export VOSK_MODEL_PATH="/home/user/Work_with_Vois/vosk-model-ru-0.42"
```
---
## Запуск сервера

1. Активируйте ```.venv ```(см. раздел установка).
2. Запустите сервер (вариант, если сервер принимает аргумент ```--model```):

```PowerShell```
```bash
python Vois_To_Text.py --model "B:\Work_with_Vois\vosk-model-ru-0.42"
```
Или, если сервер читает ```VOSK_MODEL_PATH```:

```PowerShell```
```bash
python Vois_To_Text.py

```
Логи должны показать:
```bash
Loaded Vosk model from B:\Work_with_Vois\vosk-model-ru-0.42
IPC server listening on ('127.0.0.1', 9000)
```

Если порт занят — измените ```IPC_PORT``` или завершите процесс, который занял порт.

---

## Конвертация аудио (ffmpeg)

Ваш сервер ожидает моно PCM16LE 16 kHz WAV. Используйте ffmpeg:

```bash
# Пример: mp3 -> нужный wav
ffmpeg -i input.mp3 -ar 16000 -ac 1 -sample_fmt s16 output.wav

# Пример: стерео WAV 48k -> mono 16k s16
ffmpeg -i input.wav -ar 16000 -ac 1 -sample_fmt s16 output.wav
```

---
## Отладка и типичные ошибки

1. Connection refused / Connection reset — сервер не запущен или слушает другой адрес/порт.

2. Port in use (10048) — порт занят. Убедитесь, что предыдущий экземпляр сервера не запущен:
Windows: netstat -ano | findstr :9000 затем taskkill /PID <pid> /F

3. Vosk: Failed to create a model:

 - Убедитесь, что VOSK_MODEL_PATH указывает на правильную распакованную модель (папка содержит am, graph и т.д.).

- Иногда тяжелые части rnnlm/rescore ломают загрузку — временно переименуйте их в rnnlm.disabled / rescore.disabled (скрипт в проекте делает это автоматически если нужно).

4. PowerShell: execution of scripts is disabled — разрешите выполнение (одноразово):

```bash
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```
5. Если хотите избежать установки на диск C: всегда устанавливайте виртуальное окружение и модели на выбранный диск (например B:). Никаких системных файлов на C не требуется.
---

## Рекомендуемые вспомогательные файлы

requirements.txt
```bash
vosk==0.3.45
faster-whisper==0.8.0   # опционально
uvicorn[standard]==0.22.0  # если нужен веб-интерфейс
fastapi==0.95.2            # опционально
```
.gitignore
```bash
.venv/
__pycache__/
*.pyc
*.log
.env
models/
```
run_server.ps1 (Windows)
```bash
. .\.venv\Scripts\Activate
$env:VOSK_MODEL_PATH = "B:\Work_with_Vois\vosk-model-ru-0.42"
python Vois_To_Text.py --model $env:VOSK_MODEL_PATH
```
run_server.sh (Linux)
```bash
source .venv/bin/activate
export VOSK_MODEL_PATH="/home/user/Work_with_Vois/vosk-model-ru-0.42"
python Vois_To_Text.py --model "$VOSK_MODEL_PATH"
```
