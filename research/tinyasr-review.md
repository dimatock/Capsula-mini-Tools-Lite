# Обзор TinyASR от Telegram и его интеграции с Capsula-mini-Tools-Lite

Дата обзора: 2026-12-29. Код проекта не изменялся (создан только этот Markdown-файл в `research/`). Проект TinyASR активно менялся в день обзора (в том числе за несколько часов до проверки полностью сменилась лицензия), поэтому ссылки на код и веса ниже закреплены на конкретные хеши коммитов.

**Изученные первоисточники (ревизии):**

- Код и git-репозиторий `dkaraush/tinyasr`: ветка `main` на коммите [`c2e03f26442ab2e4b9e14c3919a85eede2f86d84`](https://github.com/dkaraush/tinyasr/tree/c2e03f26442ab2e4b9e14c3919a85eede2f86d84) (2026-12-29 14:22 UTC). Версия API/формата в этом коде — `tinyasr_version() == 10` ([`src/lib.rs`](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/src/lib.rs#L85-L87)).
- Веса на Hugging Face `TelegramMessenger/TinyASR`: ревизия [`0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239`](https://huggingface.co/TelegramMessenger/TinyASR/tree/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239) (2026-12-29 14:22 UTC). Репозиторий открытый, `gated: false` — скачивается без токена и аккаунта.
- Интеграция в штатный клиент `TelegramMessenger/Telegram-Android`: коммит [`4a0740dc2a41e53bbb563eee9dafdcf3999bb8d7`](https://github.com/TelegramMessenger/Telegram-Android/tree/4a0740dc2a41e53bbb563eee9dafdcf3999bb8d7) (ветка `master`).
- Локальный код Capsula: checkout `091f21b2f8820f5c7288de792d25363001df5652`. Локальные пути ниже даны от корня `Capsula-mini-Tools-Lite`.

**Что проверено собственными руками, а что является заявлением автора:**

- Собственно проверено: исходники Rust/C, заголовки C API, конфиги и манифест весов, код `Telegram-Android`, реестр версий crates.io/PyPI, HTML-таблица официального бенчмарка (извлечены точные значения атрибутов `data-wer`/`data-cer`, а не округлённые числа из статей). Фактически скачан файл `models/en-ru-uk.tzf.gz`: его SHA-256 (`5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53`) совпал с полем `runtime_sha256` в [`checkpoints/manifest.json`](https://huggingface.co/TelegramMessenger/TinyASR/blob/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/checkpoints/manifest.json); распакованный размер `.tzf` и `.onnx` получен по заголовкам gzip (`gzip -l`), первые байты распакованного файла — `TZF3B`.
- **Не выполнялось:** сборка Rust-библиотеки, запуск модели на ПК или колонке, собственные замеры WER, скорости и потребления RAM. Все цифры WER, скорости (× realtime) и RAM ниже — заявления автора на его стендах и датасетах; это явно отмечено.

---

## 0. Неоднозначность названия TinyASR и что именно официально «от Telegram»

Название **TinyASR** неоднозначно. Нас интересует **on-device ASR 2026 года от разработчика Dmytro Karaush (`dkaraush`)**, а не одноимённые учебные репозитории.

### Что является первоисточником целевого проекта

1. **Код:** репозиторий [`github.com/dkaraush/tinyasr`](https://github.com/dkaraush/tinyasr) (аккаунт физического лица Dmytro Karaush, а не организация `TelegramMessenger` на GitHub; в поле `company` его профиля GitHub организация не указана).
2. **Веса и модельная карточка:** репозиторий [`huggingface.co/TelegramMessenger/TinyASR`](https://huggingface.co/TelegramMessenger/TinyASR) в организации **`TelegramMessenger`**. По API Hugging Face у этой организации `fullname: "Telegram Messenger"`, **`isVerified: true`** (официально верифицированный аккаунт Telegram), на момент проверки в ней ровно одна модель — `TinyASR` (`numModels: 1`).
3. **Подтверждение от самого приложения Telegram:** официальный репозиторий [`TelegramMessenger/Telegram-Android`](https://github.com/TelegramMessenger/Telegram-Android) включает именно этот проект:
   - в [`.gitmodules`](https://github.com/TelegramMessenger/Telegram-Android/blob/4a0740dc2a41e53bbb563eee9dafdcf3999bb8d7/.gitmodules) прописан git-сабмодуль `TMessagesProj/jni/tinyasr` с URL `https://github.com/dkaraush/tinyasr.git` (пин сабмодуля в проверенном `master` — коммит `70dc7786290e6481693242ab9f296b6e446576e1` от 2026-12-05). В том же `.gitmodules` у `dkaraush` размещены и другие сабмодули Telegram (`tlottie`, `wallet-engine`, `jlatexmath-android`) — дополнительное подтверждение, что это разработчик Telegram;
   - JNI-мост [`TMessagesProj/jni/tinyasr_jni.c`](https://github.com/TelegramMessenger/Telegram-Android/blob/4a0740dc2a41e53bbb563eee9dafdcf3999bb8d7/TMessagesProj/jni/tinyasr_jni.c) обслуживает Java-класс `org.telegram.ui.Dictation.DictationAsr` (офлайн-диктовка и транскрибация речи в Telegram для Android). В `jni/prebuild/include/tinyasr/tinyasr.h` лежит заголовок версии 8, то есть встроенный в приложение бинарный движок отстаёт от последнего `main` (версия 10);
   - файлы моделей (`tinyasr` линии по языкам, `tinylid`, `silero-vad`, `tinypar`) **не зашиты в APK**: клиент скачивает их с серверов Telegram в gzip-виде через MTProto-метод `messages.getTranscriptionModels` (layer 234) и запрашивает их под номер `tinyasr_version()` — см. [`DictationModels.java:1-3, 188-189`](https://github.com/TelegramMessenger/Telegram-Android/blob/4a0740dc2a41e53bbb563eee9dafdcf3999bb8d7/TMessagesProj/src/main/java/org/telegram/ui/Dictation/DictationModels.java#L1-L3).

Отдельной записи про TinyASR на официальном блоге `telegram.org/blog` найти не удалось: публичная публикация шла через верифицированный Hugging Face `TelegramMessenger` и код `dkaraush`. Для наших целей официальный серверный API `messages.getTranscriptionModels` **не нужен и не рекомендуется** (он привязан к клиенту/аккаунту Telegram): те же веса лежат открыто на Hugging Face.

### Похожие названия, которые легко перепутать

- [`jamesparsloe/tinyasr`](https://github.com/jamesparsloe/tinyasr) (создан в январе 2024, последний push — март 2024) — несвязанный учебный проект «Hacking on tiny decoder-only transformers for ASR. This is very much a toy project». К Telegram и Zipformer отношения **не имеет**.
- Пакет PyPI [`tinyasr`](https://pypi.org/project/tinyasr/) версии `0.2.0` — **сторонние Python-биндинги и CLI** проекта [`yshalsager/tinyasr-python`](https://github.com/yshalsager/tinyasr-python) (в описании прямо написано *«Independent Python bindings and a command-line tool»*), опубликованы 2026-12-22. Это **не официальный Python-пакет Telegram**: требуется CPython ≥ 3.12, готовые wheel-файлы выложены только для `macosx_14_0_arm64` и `manylinux_2_28_x86_64` (готового wheel для ARM64 Linux нет), README пакета помечен `GPL-3.0-or-later`. На MicroPython колонки он не работает в принципе.
- Статьи от 26–28 декабря 2026 и даже от 29 декабря местами цитируют `GPL-3.0` и лицензионное исключение для App Store — на момент вечера 29 декабря это уже **устарело** (см. раздел 5 о лицензии).
- Сильно различаются и версии API:
  - git `main` (`c2e03f2`, 29.12) — `version() == 10`, одна языковая сессия (обязательно один язык);
  - пакет crates.io `tinyasr 0.1.0` (опубликован 16.12.2026, других версий на crates.io нет) — `version() == 9`, лицензия `GPL-3.0-or-later` (проверено скачиванием и распаковкой `.crate` архива);
  - коммит `39021c5372` от 23.12.2026 (`disallow passing multiple or none languages to tinyasr, forces to detect via tinylid`) — именно здесь появился запрет списка языков. Более старые сборки (в т.ч. встроенная в Telegram Android) список языков допускали.

---

## 1. Что за модель: состав паков, языки и точные размеры

### Это библиотека + набор из 38 паков, а не одна мультиязычная модель на 75 языков

TinyASR состоит из:

- кроссплатформенной библиотеки инференса на Rust (без внешних crate-зависимостей) с C API и сборкой WebAssembly;
- **38 отдельных ASR-паков** в формате `models/*.tzf.gz`. По [`checkpoints/manifest.json`](https://huggingface.co/TelegramMessenger/TinyASR/blob/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/checkpoints/manifest.json) (40 записей = 38 ASR-паков + `tinylid` + `tinypar`) **12 паков имеют архитектуру `zipformer`, а 26 — `zapformer`** (более поздняя вариация Zipformer, `arch=1`).

По README покрываются **75 языков и вариантов письменности**. В карточке Hugging Face (`cardData.language`) перечислен 74 кода, страница бенчмарка покрывает **73 языка** (209 тестовых строк). Разница в счётчиках объясняется тем, что в «75» учитываются варианты письменности/диалектные коды самих моделей (например `uz-Latn`/`uz-Cyrl`, `ku-Kurmanji`/`ku-Sorani`), а коды в метаданных HF и коды внутри `.tzf` не полностью совпадают. Библиотека **не хранит у себя фиксированного списка языков**: коды берутся из заголовка загруженного `.tzf` (`tinyasr_lang(m, i)` / `models.langs()`).

### Русский язык: в каком паке и какой код

Отдельного русского пака `ru` нет. Русский (`ru`) входит в мультиязычный пак **`en-ru-uk`** вместе с английским и украинским:

- коды языков, прописанные в паке: `["en", "ru", "uk"]` — см. [`checkpoints/float32/en-ru-uk/config.json`](https://huggingface.co/TelegramMessenger/TinyASR/blob/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/checkpoints/float32/en-ru-uk/config.json) (`text_config: "lang.0": "en", "lang.1": "ru", "lang.2": "uk"`). Украинский дополнительно маркируется характерной буквой `own: "ґҐ"`;
- размер скачивания `en-ru-uk.tzf.gz` — **31,85 МиБ** (в таблице README округлено до `31.9 MiB`);
- **код языка для API — ровно `"ru"`**. Строка `"ru-RU"`, `NULL`, пустая строка или `"en,ru"` в версии 10 вызывают ошибку создания сессии/задачи (функция `one_lang` в [`src/lib.rs`](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/src/lib.rs)). Это важно для нашего `micro_asr`, у которого язык по умолчанию — `ru-RU` (см. п. 7).

### Точные размеры файлов (проверено по скачанным файлам и API HF)

| Файл на HF (`TelegramMessenger/TinyASR`) | Размер скачивания (gzip) | Размер после распаковки | Назначение и обязательность |
|---|---:|---:|---|
| `models/en-ru-uk.tzf.gz` | **33 400 935 Б (31,85 МиБ)** | **`en-ru-uk.tzf`: 38 257 705 Б (36,49 МиБ)** | Сам распознаватель для `en`, `ru`, `uk` (включая пунктуацию, капитализацию, таймстемпы и end-of-turn голову). Обязателен |
| `models/silero_vad.onnx.gz` | 1 936 861 Б (1,85 МиБ) | `silero_vad.onnx`: 2 204 103 Б (2,10 МиБ) | Silero VAD (v5/v6) — **обязательный второй аргумент** при загрузке `Models` |
| `models/tinylid.bin.gz` | 3 877 996 Б (3,70 МиБ) | `tinylid.bin` (порядка ~4 МиБ) | Определение языка речи `tinylid` на 78 языков (4-bit энкодер Whisper-tiny). Нужен только если язык заранее неизвестен; для русского помощника можно не грузить |
| `models/tinypar.tpar.gz` | 714 826 Б (0,68 МиБ) | `.tpar` (~0,7 МБ) | Деление длинного текста (>300 символов) на абзацы/строки. Для коротких голосовых команд не нужен |
| `checkpoints/float32/en-ru-uk/model.safetensors` | — | 264 887 600 Б (~252,6 МиБ) | **Float32** мастер-чекпоинт для fine-tuning/обучения. Rust-рантайм его **не читает** (читает только TZF) |

Весь набор из 38 ASR-паков в сжатом виде занимает от ~28,7 до ~37,9 МиБ на пак (минимум — `en-fa.tzf.gz` 30 111 631 Б, максимум — `yue.tzf.gz` 39 728 127 Б), то есть более 1,2 ГБ суммарно — на сервере нужен **только `en-ru-uk`**, а не все модели.

**Два важных следствия по формату доставки и запуску:**

1. **`.tzf.gz` и `silero_vad.onnx.gz` должны быть распакованы на стороне хоста.** Библиотека gzip сама не распаковывает: `tinyasr_load` принимает несжатые байты в памяти, а `tinyasr_load_file` — пути к **несжатым** `.tzf` и `.onnx` на диске (комментарии в [`include/tinyasr.h`](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/include/tinyasr.h), `src/lib.rs`). На диске сервера удобно хранить уже распакованные файлы.
2. **Не делайте полный `git clone` репозитория без необходимости.** Модели лежат внутри git **обычными бинарными blob-ами, а не через Git LFS** (проверено запросом размера blob `models/en-ru-uk.tzf.gz` — ровно 33 400 935 Б, файла `.gitattributes` нет). GitHub API сообщает размер репозитория `2 023 603` КБ (~1,93 ГиБ). Обычный `git clone` или `cargo` git-зависимость скачают сотни мегабайт/гигабайты чужих моделей и историю. Лёгкий способ — `git clone --filter=blob:none --sparse` с ограничением на `src`, `include`, `Cargo.toml` (команды — в разделе 6), а веса скачать напрямую с HF через `curl`/`hf download`.

---

## 2. Архитектура модели, квантование и формат весов

### Архитектура `en-ru-uk` (Zipformer + TDT/LSTM)

По [`config.json`](https://huggingface.co/TelegramMessenger/TinyASR/blob/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/checkpoints/float32/en-ru-uk/config.json), [`train/README.md`](https://huggingface.co/TelegramMessenger/TinyASR/blob/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/train/README.md), рецепту [`train/recipes/zipformer_tdt.json`](https://huggingface.co/TelegramMessenger/TinyASR/blob/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/train/recipes/zipformer_tdt.json) и истории коммитов (`d573661` — *«en-ru-uk model with tdt and lstm»*):

- **Семейство:** `architecture: "zipformer"` — рецепт `zipformer_v9a` (каузальный Zipformer-энкодер семейства Zipformer2; в заголовке `lib.rs` стриминговый проход назван «Zipformer2 transducer»). Это **не** Zapformer: в отличие от 26 новых паков на Zapformer v10 c6, `en-ru-uk` относится к 12 ранним Zipformer-пакам.
- **Энкодер:** 6 стеков, суммарно 15 энкодерных слоёв (`num_encoder_layers = 2,2,3,3,3,2`); размерности скрытого слоя `192, 256, 384, 512, 384, 256`; коэффициенты дownsampling `1, 2, 4, 8, 4, 2`; ширина chunk 16, левый контекст 128, `pos_dim = 48`, ядра Conv-модулей `31,31,15,15,15,31`. Класс размера модели в шапке официального бенчмарка указан как **~60M параметров**.
- **Трансдьюсер TDT + LSTM-декодер:** `use-transducer: 1`, `use-attention-decoder: 0`, TDT-длительности `0,1,2,3,4` (Token-and-Duration Transducer — предсказывает не только токен, но и скачок по временным кадрам); LSTM-декодер `lstm-hidden = 512` (`decoder_dim = 512`, `joiner_dim = 512`, `context = 2`).
- **Токенизатор и словарь:** SentencePiece BPE, отдельный блок на каждый язык (`tokenizer_size = 1024`), суммарный словарь пака **`vocab = 3104`**. Токены сами содержат пунктуацию и капитализацию (отдельная пунктуационная модель не нужна). Словари `.model` лежат и отдельно в `checkpoints/float32/en-ru-uk/tokenizer/`, но для инференса они уже зашиты в `.tzf` — подкладывать их рантайму не требуется.

### Как работает распознавание: стриминг, два прохода и готовый файл

В [`src/lib.rs`](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/src/lib.rs) и `include/tinyasr.h` описаны два режима:

1. **`Session` (`tinyasr_session_*`):**
   - потоковый стриминговый проход трансдьюсера (всегда жадный, greedy) выдаёт `partial` и финализированные слова `commit` с точностью до слова (`{"text","start","end"}`);
   - на паузах и в конце предложения запускается более точный **второй проход по полному контексту** (`full-context second pass`) с beam search (`beam = 4` по умолчанию; `beam = 1` — greedy, самый быстрый);
   - встроенная **end-of-turn голова** определяет, закончил ли говорящий мысль: событие `{"type":"eou","at":...,"p":0.93}`, при `p > 0.5` на паузе предложение считается завершённым; если головы в модели нет, предложение закрывается после 1,6 с тишины. (`en-ru-uk` имеет end-of-turn голову — см. `checkpoints/README.md` про `eou_head.dequantized.safetensors`.)
2. **`Transcription` (`tinyasr_file_*`):**
   - режим для **уже записанного аудио** (или подачи аудио кусками): только full-context проход по предложениям/кускам, нарезанным по паузам;
   - подача PCM и выгребание результатов через `push` / `next` / `finish`; в C API результат `tinyasr_file_next` — это **JSON-массив объектов `{"text","start","end"}`** (строку нужно склеивать в обёртке), в Rust API итератор отдаёт `Vec<Word>` напрямую;
   - по заявлению автора, благодаря скользящему окну аудиобуфер занимает постоянные **~2–3 МиБ RAM** даже на длинных записях.

В обоих режимах есть таймстемпы слов; дополнительно есть **context biasing** (`set_context` / `set_context_phrases` в Rust, `tinyasr_session_set_context` / `tinyasr_file_set_context` в C, score по умолчанию `1.5`): подсказка модели фраз из текста (имена контактов, названия чатов/устройств), чтобы повысить шанс правильного написания редких слов.

**Формат входного аудио:** строго **моно, 16 кГц, `float32` в диапазоне `[-1, 1]`** (`SAMPLE_RATE = 16_000` в `lib.rs`). Наш `micro_asr` хранит и передаёт в движок PCM `s16le` 16 кГц моно — значит конвертировать `s16le` в `float32` (`int16 / 32768.0`) проще и дешевле всего **на внешнем сервере**, а не тратить float-буферы в куче MicroPython на колонке.

### Формат весов `.tzf` и квантование

- **Квантование QAT** (quantization-aware training, с рецепта [`train/README.md`](https://huggingface.co/TelegramMessenger/TinyASR/blob/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/train/README.md)) с параметрами **`all=4g64,join=8,dec=8,embed=8`**:
  - основные матричные веса энкодера — **4 бита на вес с группой масштабирования 64** (`4g64`);
  - joiner, декодер и embeddings квантуются в **8 бит** (`join=8, dec=8, embed=8`).
  Таким образом, «INT4» — основной формат весов энкодера, но не каждый тензор 4-битный. В `src/model.rs` явно видно: тензор хранится либо как `f32`, либо как целочисленные коды со шкалой на `group` весов в строке; часть данных в половинной точности (`f16`-подобный разбор в `model.rs`).
- **Контейнер `.tzf` — собственный бинарный формат TinyASR**, не ONNX, не GGUF и не safetensors:
  - для `en-ru-uk` в `config.json` указан `format: "TZF3"`, фактические первые байты скачанного файла — `TZF3B` (магия 4 байта `TZF3` и подверсия);
  - библиотека версии 10 читает контейнеры `TZF1`–`TZF7` (проверка четырёхбайтной магии и размеров каждого тензора в `src/model.rs`, строки 272–301). TZF3 отличается наличием блока текстовых настроек языков (`lang.K`, коды и правила письма языка) — поэтому язык модели описывается самим файлом;
  - несовместимость версий защищена явно: загрузчик проверяет формат при загрузке и на чужом или слишком новом файле возвращает ошибку (`NULL` + причина в `err` в C API), а не продолжает с неверными весами.
- **Почему нельзя подсунуть модель в стандартный Whisper/vLLM/ONNX-рантайм:**
  - TZF — закрытый по инструментам, но открытый в исходниках формат, и инференс требует специализированных ядер `tinyasr` (свой greedy/beam поиск TDT, LSTM-декодер, встроенный парсер Silero VAD ONNX в `src/onnx.rs` — **не полноценный ONNX Runtime**);
  - GPU/CUDA-бэкенда у `tinyasr` **нет вообще** — библиотека строго CPU-only (её GPU-опция в сторонних репозиториях — это уже другой движок, faster-whisper);
  - vLLM, TGI, llama.cpp, whisper.cpp и стандартный ONNX Runtime модель не загрузят. Поддержку формата в `sherpa-onnx` сообщество пока только запросило — открытый issue [`k2-fsa/sherpa-onnx#4607`](https://github.com/k2-fsa/sherpa-onnx/issues/4607) (не готовая поддержка).

---

## 3. Языки и заявленная точность, особенно русский

### Как устроен официальный бенчмарк (важные оговорки)

Источник — официальная страница [`dkaraush.github.io/tinyasr/benchmark.html`](https://dkaraush.github.io/tinyasr/benchmark.html) (исходник `benchmark.html` в корне git-репо на коммите `c2e03f2`). Методика на самой странице:

- **«73 languages and 209 benchmarks (up to 400 clips per benchmark)»**: каждая ячейка посчитана максимум по **400 аудиоклипам**, а не по полному тестовому набору датасета;
- TinyASR в таблице тестировался в режиме **full-context `beam = 4`** (второй/файловый проход с широким beam), а не в чистом потоковом режиме greedy;
- в шапке таблицы стоят средние WER: у TinyASR **12,3 по 209 строкам**, у Google MLKit Basic — **16,5 по 80 строкам** (у конкурентов разное число поддерживаемых языков и потому разный набор строк в среднем!). Сравнивать общие средние напрямую некорректно — корректнее смотреть одни и те же строки на одном языке.

### Русский язык: точные цифры из `benchmark.html` (WER %, чем меньше, тем лучше)

Ниже — извлечённые напрямую из HTML значения `data-wer` (в скобках для TinyASR дан `data-cer` — процент ошибок по символам) для всех пяти русских тестов страницы. Везде подвыборка `n=400` клипов (проверено по атрибуту `title` ячеек):

| Датасет (400 клипов) | TinyASR WER (CER) | MLKit Basic | Apple Dictation | Whisper Tiny (39M) | Whisper Small (244M) | Whisper Large v3 (1,55B) | GigaAM Multi v2 (776M) |
|---|---:|---:|---:|---:|---:|---:|---:|
| [FLEURS](https://huggingface.co/datasets/google/fleurs) (`ru/fleurs`) | **5,11 (1,38)** | 11,57 | 10,75 | 34,55 | 10,01 | 3,37 | **2,70** |
| [Common Voice 17](https://commonvoice.mozilla.org/en/datasets) | **7,58 (2,08)** | 15,29 | 14,17 | 49,09 | 17,14 | 5,17 | **2,09** |
| Common Voice 27 | **6,16 (1,45)** | 13,17 | 14,20 | 43,86 | 14,93 | 6,10 | **1,95** |
| [GOLOS (crowd)](https://huggingface.co/datasets/SberDevices/Golos) | **16,69 (7,07)** | 19,21 | 17,40 | 90,42 | 29,65 | 14,32 | **3,43** |
| [RuLibriSpeech](https://huggingface.co/datasets/bond005/rulibrispeech) | **12,48 (3,54)** | 23,84 | 21,21 | 52,78 | 23,13 | 8,82 | **3,20** |

Пояснения к столбцам:

- Apple Speech (`Apple Speech`) для русского в таблице **не тестировался / недоступен** (пустые ячейки, в README прочерк `—`), поэтому столбец опущен; вместо него дан Apple Dictation.
- В README карточки модели указаны округлённые строки русского: FLEURS `5.1 / 1.4` (TinyASR) против `11.6 / 3.4` (MLKit) и `10.8 / 3.0` (Apple Dict); Common Voice 17 — `7.6 / 2.1` против `15.3 / 5.4` и `14.2 / 4.5`. Это совпадает с точными числами выше.
- Размеры конкурентов из шапки той же таблицы: Whisper Tiny — 39M параметров / 78 МБ скачивание, Whisper Small — 244M / 488 МБ, Whisper Large v3 — 1,55B / **3,1 ГБ**, GigaAM Multi v2 — **776M параметров / ~1,5 ГБ** скачивание. То есть GigaAM Multi v2 и Whisper Large v3 **существенно точнее** TinyASR на русском (особенно на GOLOS и RuLibriSpeech), но весят в **40–90 раз больше** в скачивании. TinyASR сравнивается по размеру с пакетами ~30–50 МБ (MLKit, собственно сам TinyASR).

### Главные выводы по точности для нашей колонки

1. **По отношению «точность / размер» результат сильный:** пак за 31,85 МиБ gzip (31,9 МиБ) заметно лучше MLKit Basic и Apple Dictation во всех пяти русских тестах и лучше Whisper Small на FLEURS/CV17/CV27/GOLOS (и немного на RuLibriSpeech: 12,48 против 23,13 — здесь заметно лучше). В бенчмарке это читаемая/дикторская речь без комнатного шума.
2. **Часто цитируемая в СМИ цифра «7,77% у TinyASR против 14,15% у Whisper Tiny» — про английский FLEURS, а не про русский.** На русском FLEURS у Whisper Tiny в этом бенчмарке вообще 34,55% WER. Не переносите английские цифры на русский.
3. **Разброс между датасетами огромный:** FLEURS (чистая читаемая речь) даёт **5,11% WER**, а `GOLOS (crowd)` — уже **16,69% WER** (в 3,3 раза больше ошибок). Для ассистента, который слушает человека через комнату поверх музыки/ТВ и реверберации, ориентироваться на «5% ошибок» нельзя.
4. **Все тесты — готовые аудиофайлы датасетов, а не микрофоны Капсулы Мини.** В бенчмарке нет оценки дальнего поля (far-field), 4-микрофонного массива, эхоподавления и специфического моно-микса источника `mics`. Какой микс 4 PDM-микрофонов реально отдаёт Pulse-источник `mics` в `MicroHalMic` и как он звучит на расстоянии 2–3 метра, нужно проверять только на самой колонке. Прямого сравнения с Yandex SpeechKit (`yandexv1`) в бенчмарке TinyASR нет (Yandex SpeechKit там не измерялся).
5. Для полноты: в том же паке `en-ru-uk` есть украинский (`uk`: FLEURS 6,5 / 1,8, CV17 8,6 / 2,0 в таблице README). Другие паки покрывают основные европейские и азиатские языки; в HF `cardData.language` есть `ru` среди 74 тегов.

---

## 4. Runtime, CPU, потоки, RAM и совместимость с ARM Linux

### Устройство библиотеки и зависимости

По [`Cargo.toml`](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/Cargo.toml) и исходникам:

- Язык — **Rust, `edition = "2024"`** (нужен компилятор Rust **≥ 1.85**; лучше свежий stable через `rustup`).
- **Ноль внешних зависимостей crates.io:** секция `[dependencies]` пустая (`[features] default = ["std"]`, `c-api = []`). Не нужны ни ONNX Runtime, ни PyTorch, ни ffmpeg, ни CUDA. Silero VAD читается собственным минимальным парсером ONNX (`src/onnx.rs`), а не библиотекой onnxruntime.
- `crate-type = ["rlib", "staticlib"]`: при сборке `cargo build --release --features c-api` получаются **статическая библиотека `target/release/libtinyasr.a`** и Rust-овская `rlib`. Заголовки для C — `include/tinyasr.h` и `include/tinylid.h`.
  - Динамическая библиотека **`.so` (`cdylib`) в `Cargo.toml` не объявлена** — чтобы получить `.so` для `dlopen`/`ctypes`/`ffi`, надо либо добавлять `"cdylib"` в `crate-type` и пересобирать, либо компоновать собственный C shared wrapper вокруг `libtinyasr.a`.
- Профиль релиза: `opt-level = 3`, `lto = "thin"`, `codegen-units = 1`, **`panic = "abort"`**. Последнее важно при встраивании в чужой процесс (например в MicroPython через FFI): непойманная паника внутри Rust-вызова аварийно завершит **весь процесс агента**. Загрузчик модели проверяет границы и размеры структур, но FFI-вызовы всё равно надо считать недоверенной границей для системного процесса.
- Линковка на Linux при статической сборке C-приложения с `libtinyasr.a` требует системных библиотек `pthread`, `dl`, `m` (`-lpthread -ldl -lm`). Есть и режим `no_std` (без стандартной библиотеки Rust, с аллокатором через `malloc` хоста), но в `no_std` библиотека работает в **одном потоке** и `set_threads` не действует (`tinyasr.h`).
- **CPU-only**: ни CUDA, ни Metal/Vulkan backend-ов для инференса нет. GPU для TinyASR не нужна и не используется.

### Совместимость с ARM Linux и диспетчеризация SIMD

Совместимость на уровне архитектуры — **да, ARM Linux официально поддерживается**, причём как 64-битный `aarch64`, так и 32-битный `arm` (Linux и Android):

- **aarch64:** в [`src/kernels.rs`](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/src/kernels.rs#L1393-L1445) реализованы три целочисленных пути ядра: **`i8mm`** (инструкции матричного умножения `smmla`, ARMv8.6+), **`dotprod`** (`sdot`, ARMv8.2+), и обычный **`neon`** (`Path::Neon`). Плюс есть пути `F32` и `Scalar`.
- **32-bit ARM (`target_arch = "arm"`, Linux/Android):** свой путь `Path::Neon` (32-битные ядра ARM добавлены коммитом `166da6b` от 02.12.2026). Наши целевые SoC 64-битные, так что этот путь скорее справочный.
- **x86_64:** AVX-512 VNNI, AVX-VNNI, AVX2, AVX и скалярный/f32 fallback (runtime-выбор по уровню CPU).
- **WebAssembly:** SIMD128 и relaxed SIMD (`web/tinyasr*.wasm` лежат прямо в репозитории), варианты с потоками и без.

Как именно выбирается ядро на aarch64 (код `kernels::path()`):

- проверка идёт **в рантайме** через `std::arch::is_aarch64_feature_detected!("i8mm")` и `"dotprod"` — специально пересобирать под каждый процессор с `-C target-feature=...` не нужно, один и тот же бинарник безопасно запустится и на новых ядрах, и на старых;
- если есть и `i8mm`, и `dotprod` (и не Apple Silicon) → выбирается `Mmla` (`i8mm`); если есть только `dotprod` → `Dot`; **если нет ни того, ни другого (как у Cortex-A53 и Cortex-A35) → автоматически выбирается `Neon`**;
- для отладки можно принудительно задать переменную окружения **`TINYASR_KERNEL=neon|dot|i8mm|f32|scalar`** (режим, которого нет у CPU, игнорируется) или `INT8_DOT=0` (переход на `f32`).

### Потоки и поведение на многоядерных системах

- По умолчанию используется **1 поток** — тот поток, из которого вызвана библиотека.
- `tinyasr_set_threads(m, n)` (Rust: `models.set_threads(n)`, требует `&mut models`, вызывать сразу после загрузки и **до** начала распознавания) создаёт `n - 1` дополнительных рабочих потоков библиотеки. Согласно `tinyasr.h`:
  - встроенные потоки между параллельными шагами **ненадолго крутятся в активном ожидании (spin), потом засыпают**; результаты вычислений побитово одинаковы при любом числе потоков;
  - в потоковых `Session` перепроверка предложения beam search выполняется на **вызывающем потоке** (её шаги слишком мелкие, чтобы делить);
  - срабатывание наследования CPU-affinity: дочерние потоки наследуют маску вызывающего потока (на Linux полезно закреплять через `sched_setaffinity`/`taskset`);
  - смешивать «большие» и «маленькие» ядра в одной параллельной задаче автор не советует: шаг ждёт самого медленного участника. На Cortex-A53 Капсулы все 4 ядра одинаковые, проблемы big.LITTLE там нет, но это одни маленькие ядра.
- Модель (`Models` / `tinyasr_models`) read-only после настройки и может обслуживать несколько сессий, но **один объект `Session` или `Transcription` (`tinyasr_file`) не потокобезопасен**. Кроме того, один встроенный параллельный шаг моделей делится одновременно только в одном месте: если параллельно идут две сессии на одной модели, вторая выполняет параллельный шаг целиком на своём потоке (`tinyasr.h`).

### Заявленная скорость (не на Cortex-A53!)

В актуальном GitHub README на коммите `c2e03f2` заявлено для **режима second-pass `beam=4` (full-context)**:

- Samsung Galaxy Z Fold7 (Snapdragon 8 Elite, ядра с i8mm/dotprod): **~48× realtime**;
- Apple Silicon M5 Pro, 4 потока: **~155× realtime**;
- WebAssembly на M5 Pro: ~65× realtime в 1 потоке (relaxed SIMD), ~90×+ в 4 потока в Chrome.

В HF-карточке на соседней ревизии остался текст с более ранними цифрами: ~39× на Z Fold7 и ~120× на M5 Pro (4 потока) — ещё одно проявление того, что документация правится каждый день.

**Для Cortex-A53 (и Cortex-A35) опубликованных замеров нет.** Обе ревизии VK Капсулы Мини построены на четырёхъядерных ARMv8.0 без `dotprod` и без `i8mm` (Amlogic A113X — Cortex-A53, ранняя Rockchip RK3308B — Cortex-A35; см. `research/yajarvis-review.md`, раздел 5.1). На них TinyASR запустится по ветке **NEON fallback**, но его скорость может быть на порядок ниже, чем у флагманского Snapdragon 8 Elite, а полный `beam=4` проход может давать заметную паузу после конца реплики. Сторонние Linux-тесты на обычных x86 vCPU есть (например [ComputingForGeeks](https://computingforgeeks.com/telegram-tinyasr-linux/) и [Big Iron](https://www.bigiron.cc/guides/telegram-tinyasr-vs-whisper-cpp-on-a-linux-cpu-measured)), но мы их не воспроизводили — к Cortex-A53 их переносить нельзя.

### Потребление RAM

- В GitHub README (`c2e03f2`) заявлено: **«taking around 120 MiB in RAM»**; в карточке HF той же даты написано: **«taking ~100 MiB in RAM»**. Разумно закладывать **~100–120 МиБ RSS** на загруженную модель с VAD (цифры заявлены автором, нами не измерены).
- Способ загрузки влияет на пиковый расход:
  - `tinyasr_load` (и `Models::load`) принимает буферы целиком и **копирует их внутрь**: если читать `.tzf` (36,5 МиБ) и `.onnx` (2,1 МиБ) в свой буфер, на время инициализации в RAM могут одновременно находиться сырые буферы (~38,6 МиБ) и собираемая внутренняя структура модели;
  - `tinyasr_load_file` (Rust: `Models::load_file(asr_path, vad_path)`) читает `.tzf` с диска **по одному тензору** и не держит сырой файл целиком параллельно с упакованной моделью. На сервере лучше использовать именно `load_file`. (VAD `.onnx` в обоих случаях читается целиком — это всего ~2,1 МиБ.)
- На сервере (ПК, ноутбук, NUC, Raspberry Pi 4/5 или любой ARM64 Linux с 1–2+ ГБ RAM) такие объёмы несущественны. На встроенной колонке с 256 МиБ DDR3 — критичны (см. ниже).

---

## 5. Лицензия: критически важная смена GPL-3.0 → Apache-2.0 (29 декабря 2026)

Почему в интернете на один и тот же проект написаны три разные лицензии:

1. **С первых коммитов (ноябрь 2026) по утро 29.12.2026** код и модели были под **GPL-3.0-or-later**. Проверено на артефакте crates.io `tinyasr 0.1.0` (16.12.2026): внутри лежит полный текст GNU GPL v3, в `Cargo.toml` указано `license = "GPL-3.0-or-later"`.
2. **28.12.2026 22:38 UTC** коммит [`8bdecc4d2b`](https://github.com/dkaraush/tinyasr/commit/8bdecc4d2b) (`license exception for app stores`) добавил исключение из GPL, позволявшее распространять приложение через Apple App Store без раскрытия исходников всего приложения. Отсюда статьи 28–29.12 про «GPL + App Store exception».
3. **29.12.2026 12:33:52 UTC** коммит [`ded454fb883c967cbb970a866170ada4b7f85fc9`](https://github.com/dkaraush/tinyasr/commit/ded454fb883c967cbb970a866170ada4b7f85fc9) — **`License update from GPL-v3 to Apache 2.0`** — полностью заменил лицензию на **Apache License 2.0**:
   - файл [`LICENSE`](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/LICENSE) — стандартный текст Apache License 2.0 (11 358 Б в git, 11 357 Б на HF);
   - `Cargo.toml` — `license = "Apache-2.0"`;
   - HF карточка: `cardData.license: apache-2.0`, тег `license:apache-2.0`, `LICENSE` тоже Apache-2.0. Файла `LICENSE-EXCEPTION` в актуальном списке файлов HF **больше нет** — отдельное App Store-исключение стало ненужным после перехода на Apache-2.0;
   - модельная карточка HF прямо распространяет Apache-2.0 и на квантованные модели `models/`, и на float32 чекпоинты `checkpoints/`; README в git явно распространяет Apache-2.0 на модели в `models/`.

### Что это значит практически и какие «GPL-ловушки» остались

- **Сейчас** брать код и веса `en-ru-uk` из git-коммита `c2e03f2` (или любого коммита `>= ded454fb`) и с HF-ревизии `0b8ad96c` можно под **Apache-2.0**: разрешено коммерческое использование, модификация, включение в закрытые продукты и статическая линковка без «вирусного» раскрытия кода вашего приложения. Условия Apache-2.0: сохранять копию лицензии и copyright/уведомления, отмечать изменённые файлы; отдельного файла `NOTICE` в корне репозитория нет (проверено деревом файлов).
- **Ловушка №1 — crates.io.** Команда `cargo add tinyasr` или зависимость `tinyasr = "0.1.0"` скачает с crates.io пакет от **16.12.2026**, у которого:
  - лицензия в метаданных и `LICENSE` — **GPL-3.0-or-later** (переиздания 0.1.1 под Apache на момент проверки нет — API crates.io возвращает `max_version = "0.1.0"`);
  - версия API/библиотеки — **9** (до запрета нескольких языков и других правок 23–29 декабря).
  Чтобы получить Apache-2.0, нужна **git-зависимость на точный коммит** (или локальный путь к клонированному исходнику закреплённого коммита), а не crates.io.
- **Ловушка №2 — сторонние биндинги и старые форки.** PyPI-пакет `tinyasr 0.2.0` (`yshalsager/tinyasr-python`, выпущен 22.12) и репозиторий `aminghaseminia/telegram-offline-asr-tinyasr` (вендорит коммит `5144cc9` от 02.12.2026, сам под лицензией GPL-3.0) содержат/собирают старый движок времён GPL. Их лицензии не стали Apache автоматически только потому, что upstream перешёл на Apache позже.
- **Данные и сторонние компоненты (упоминаются в самом README):**
  - модели обучались преимущественно на корпусе [YODAS v3](https://huggingface.co/datasets/espnet/yodas3) (ESPnet, заявлена лицензия **CC BY 3.0**; README отсылает к карточке датасета за атрибуцией отдельных источников — это аудио YouTube под разными исходными CC-лицензиями). Это лицензия обучающих данных, а не весов (веса выпущены автором под Apache-2.0), но при серьёзном коммерческом юридическом аудите стоит ознакомиться с карточкой YODAS v3;
  - детектор речи **Silero VAD** — лицензия **MIT** ([`snakers4/silero-vad`](https://github.com/snakers4/silero-vad)); если распространяете вместе с продуктом, сохраните уведомление MIT;
  - для узбекского языка отдельно указан вклад `kotib.ai` (к русскому отношения не имеет).

---

## 6. Как запустить TinyASR локально

### Сразу честно: в официальном репозитории НЕТ готового CLI и HTTP-сервера

По дереву файлов и `Cargo.toml` проверено: в репо **нет каталога `src/bin/` и секции `[[bin]]`**, нет консольной команды `./tinyasr file.wav` и нет встроенного веб-сервера. Проект задуман как **библиотека** (`rlib` для Rust + `staticlib` с C API + WASM для браузера). На странице GitHub язык репозитория определяется как `HTML` просто из-за крупного `benchmark.html` и веб-демо.

Поэтому способа запуска «скачать и сразу выполнить одну официальную команду» нет. Есть четыре реальных пути:

### Путь A. Быстро оценить русский без сборки: официальное Web-демо (WASM)

- Адрес: **<https://dkaraush.github.io/tinyasr/web/>** (код в `web/index.html` репо).
- Работает полностью в браузере на WebAssembly, модель скачивается один раз и дальше распознавание идёт локально на CPU браузера.
- Подходит, чтобы за минуту проверить качество русского на чистом речи с ноутбука. Не подходит для оценки дальнего поля 4 микрофонов Капсулы и LAN-задержек.

### Путь B. Официальная библиотека на Linux-сервере (рекомендуемый для сервера рядом с Piper)

1. **Лёгкое получение исходников на закреплённом коммите `c2e03f2` без скачивания 2 ГБ моделей из git:**

   ```bash
   mkdir tinyasr-src && cd tinyasr-src
   git init -q
   git remote add origin https://github.com/dkaraush/tinyasr.git
   git config core.sparseCheckout true
   printf 'src/\ninclude/\nCargo.toml\nLICENSE\n' > .git/info/sparse-checkout
   git fetch --depth 1 --filter=blob:none origin c2e03f26442ab2e4b9e14c3919a85eede2f86d84
   git checkout -q FETCH_HEAD
   ```

   Проверка лицензии после checkout: `head -n 3 LICENSE` должен вывести `Apache License / Version 2.0`, а в `Cargo.toml` — `license = "Apache-2.0"`.

2. **Скачивание только нужных весов с HF и их распаковка** (обратите внимание: веса в git на коммите могли отличаться от весов HF-ревизии — `manifest.json` фиксирует точную пару `runtime_sha256`, поэтому скачивать веса и проверять `sha256sum` надо по манифесту конкретной ревизии; `en-ru-uk.tzf.gz` с ревизии `0b8ad96c` проверен выше и его хеш совпал с манифестом):

   ```bash
   HF=https://huggingface.co/TelegramMessenger/TinyASR/resolve/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models
   curl -fL "$HF/en-ru-uk.tzf.gz" -o en-ru-uk.tzf.gz
   curl -fL "$HF/silero_vad.onnx.gz" -o silero_vad.onnx.gz
   echo "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53  en-ru-uk.tzf.gz" | sha256sum -c
   gzip -dk en-ru-uk.tzf.gz          # получается несжатый en-ru-uk.tzf (38 257 705 Б)
   gzip -dk silero_vad.onnx.gz       # получается несжатый silero_vad.onnx (2 204 103 Б)
   ```

3. **Сборка C API (если идём через C/C++ или `.so`):**

   ```bash
   # Нужен Rust >= 1.85 (edition 2024)
   cargo build --release --features c-api
   # Артефакт: target/release/libtinyasr.a
   # Заголовки: include/tinyasr.h, include/tinylid.h
   ```

   На Debian/Ubuntu системный пакет `rustc`/`cargo` часто старее 1.85 — надёжнее поставить toolchain через `rustup`.

4. **Запуск через маленькую собственную программу** (один процесс держит модель в памяти и обслуживает запросы):

   Вариант на **Rust** (предпочтительнее: не приходится парсить JSON-строки из C API — итератор `Transcription` сразу возвращает структуры `Word`):

   - `Cargo.toml` внешнего бинарника: `tinyasr = { path = "/opt/tinyasr-src" }` (дефолтная фича `std` включена автоматически; фича `c-api` для чистого Rust API не нужна).
   - Скелет ядра распознавания одного буфера `s16le` (сигнатуры сверены с `src/lib.rs` и `src/file.rs` на коммите `c2e03f2`):

     ```rust
     use tinyasr::{Models, Transcription};

     // Выполнить ОДИН раз при старте процесса, до оборачивания в Arc:
     let mut models = Models::load_file("en-ru-uk.tzf", "silero_vad.onnx")?;
     models.set_threads(4); // например 4 потока; по умолчанию 1

     // Функция-обработчик запроса (общий тип ошибки Box<dyn Error> позволяет и `&'static str`, и `String` через `?`):
     // fn transcribe(models: &Models, pcm_s16le: &[u8]) -> Result<String, Box<dyn std::error::Error>>
     let pcm_f32: Vec<f32> = pcm_s16le
         .chunks_exact(2)
         .map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0)
         .collect();

     let mut tr = Transcription::new(&models, "ru", 4)?; // lang="ru" ровно; beam=4 (для скорости можно 1)
     tr.push(&pcm_f32);
     tr.finish();

     // Transcription реализует Iterator<Item = Vec<Word>>
     let mut text = String::new();
     for chunk in tr {
         for w in chunk {
             if !w.join { text.push(' '); } // join=true — без пробела перед словом (китайский и т.п.)
             text.push_str(&w.text);
         }
     }
     let text = text.trim().to_owned();
     ```

     Для коротких команд `beam = 1` или `beam = 4` стоит сравнить замером на сервере: `Transcription` идёт только full-context проходом, поэтому `beam` сразу влияет и на точность, и на время ответа. Если вместо готовой записи нужен живой поток с частичными результатами и `eou` — используется `tinyasr::Session::new(&models, "ru", Options { beam: 4, low_cpu: false, ..Default::default() })` с вызовами `push(&[f32]) -> Vec<Event>` и `finish() -> Vec<Event>`.

   Вариант на **C** (если сервер-обёртка хочется компактнее по тулчейну, без Rust-крейтов):
   - `tinyasr_models *m = tinyasr_load_file("/opt/asr/en-ru-uk.tzf", "/opt/asr/silero_vad.onnx", err, sizeof err);` — один раз при старте;
   - `tinyasr_set_threads(m, 4);` — сразу после загрузки;
   - на запрос: `tinyasr_file *f = tinyasr_file_new(m, "ru", 4, err, sizeof err);`, затем `tinyasr_file_push(f, pcm_float_ptr, n_samples)` и цикл `const char *j = tinyasr_file_next(f)` (до и после `tinyasr_file_finish(f)`), пока функция не вернёт `NULL`. Каждый `j` — это JSON-массив `[{"text":"...","start":...,"end":...}]`, значения `text` надо склеить. В конце `tinyasr_file_free(f)`. При остановке сервера — `tinyasr_free(m)`.
   - компоновка примера на C: `cc -O2 server.c target/release/libtinyasr.a -lpthread -ldl -lm -o asr_server`.

5. **Нужен ли `tinylid` и `tinypar` при локальном запуске:** для русского помощника — **нет обоих**. Язык жёстко задан `"ru"`, текст короткий. Это экономит ~4 МиБ модели LID, её рабочую память и время классификации языка.

### Путь C. Сторонние готовые обёртки — можно для быстрого прототипа, но с оговорками

#### C1. `aminghaseminia/telegram-offline-asr-tinyasr`

Репозиторий [`aminghaseminia/telegram-offline-asr-tinyasr`](https://github.com/aminghaseminia/telegram-offline-asr-tinyasr) (не связан с Telegram, прямо помечен «Not affiliated with Telegram», на момент проверки ~6 звёзд).

Что даёт из коробки: Makefile-сборку, бинарь `bin/tinyasr-cli` (`-m`, `-v`, `-l`, `-b` beam, `-t` потоки, `--json`), C API, ctypes-пример, OpenAI-совместимый сервер `POST /v1/audio/transcriptions` на `127.0.0.1:8000` и Docker Compose.

Оговорки, найденные при чтении его `README.md` и `server/app.py` (не по описанию):

- **Старый вендорный движок и GPL:** в `vendor/tinyasr` зафиксирован коммит `5144cc9` от **2026-12-02** (до введения v10 и до смены лицензии), сам пакет под **GPL-3.0**. Клиент Telegram 13.4.4 использовал похожий старый пин, поэтому автор заявляет «как в приложении».
- **Перезагрузка модели на каждый HTTP-запрос:** бэкенд `tinyasr` в `server/app.py` работает через `subprocess.run([STATE["cli"], ...])` — то есть на каждую транскрибацию **запускается отдельный процесс CLI, который заново читает и инициализирует `.tzf` (36,5 МиБ) и VAD с диска**. Для коротких голосовых команд это лишняя задержка и скачки RSS на каждую реплику. Кроме того, временные файлы и конвертация через `ffmpeg` для не-WAV входов.
- **Несоответствие документации формату:** его README называет модели `en-ru-uk` «TZF7» и «33 MB gz», хотя актуальный пак с HF — `TZF3B` и 31,85 МиБ (это просто относится к старой документации/старым сборкам).
- **Формат HTTP не совпадает с простым POST `micro_asr`:** сервер принимает `multipart/form-data` (поле `file`), тогда как наш `micro_asr` умеет штатно слать бинарное тело напрямую. Придётся городить multipart-кодирование в MicroPython или прокси.
- Если всё же использовать его CLI напрямую — передавать строго одну языковую кодовую пару или `-l ru` (его опция `-l en,ru,uk` гоняет распознавание **по очереди во всех трёх языках** и выбирает лучший вариант — это утраивает время инференса).

#### C2. `yshalsager/tinyasr-python` (PyPI `tinyasr`)

- Сторонние Python-биндинги + CLI, Python ≥ 3.12 (`pip install --only-binary=:all: tinyasr` или `uv tool install ...`). Готовые wheel — только для macOS arm64 и Linux x86_64 (`manylinux_2_28_x86_64`); на ARM64 Linux понадобится сборка из исходников.
- Выпущен 22.12.2026 — до запрета мульти-язычного режима (23.12) и до Apache-2.0 (29.12), README помечен GPL-3.0.
- На колонке (MicroPython) неприменим. На обычном x86_64 сервере с Python 3.12+ подходит только для чернового теста качества, после чего лучше перейти на собственный сервис на актуальном Apache-коммите с однократной загрузкой модели в память.

---

## 7. Оценка интеграции в Capsula-mini-Tools-Lite

### 7.1 Как сейчас устроен тракт ASR → LLM → TTS (проверено по локальному коду)

| Место в коде | Что реально делает сейчас |
|---|---|
| `core/bins/micro_p_libs/micro_agent/modules/speech.py:25` | `DEFAULT_ASR_ENGINE = "yandexv1"`. `Speech` хранит `asr_engine` и пороги записи |
| `speech.py:131-137` (`Speech._make_asr`) | Создаёт `micro_asr.ASR(engine=self.asr_engine, mic=lambda: MicroHalMic(source=self.mic_source, settle_ms=0))`. **Ни `language`, ни `engine_options` сейчас НЕ передаются** |
| `core/bins/micro_p_libs/micro_agent/agent.py:1231-1256` (`build_speech`) | Передаёт в `Speech` движок из `settings.get("asr", "engine")`, пороги VAD и `max_seconds`; параметра для `asr_options`/`host`/`port` **нет** |
| `core/bins/micro_p_libs/micro_agent/settings.py:54-59` | `DEFAULTS["asr"]`: `engine="yandexv1"`, `threshold_db="-55.0"`, `min_speech="0.13"`, `silence="1.5"`. (В `README` в тексте упомянуто `-55`/`1.5` — это совпадает с `settings.py`, а не с внутриклассовыми дефолтами `speech.py` `-48`/`0.8`) |
| `core/bins/micro_p_libs/micro_asr/config.py:9, 53-61` | Язык по умолчанию **`"ru-RU"`** и `sample_rate=16000`, если `language`/`engine_options` не переданы |
| `core/bins/micro_p_libs/micro_asr/asr.py:237-351` | `listen()` записывает PCM `s16le` моно 16 кГц чанками по 640 Б в `bytearray` **в кучу MicroPython** (до 25 с ≈ до 800 КБ), конец фразы определяет **простой пороговый по dB `SpeechDetector`** (`vad.py`). Затем **после окончания записи** синхронно вызывается `self._engine.recognize(prepared)` |
| `core/bins/micro_p_libs/micro_asr/engines/base.py` | Интерфейс `Engine`: `open(language, sample_rate, **options)`, `format()` → `AudioFormat(16000)` (только моно `s16le`), `capabilities()`, `recognize(pcm) -> str` (пустая строка = тишина/шум), `close()`. Движок не трогает микрофон |
| `core/bins/micro_p_libs/micro_asr/engines/registry.py:34-59` | Встроенные регистрируются лениво в `_load_builtins()` (`fake` и `yandexv1`). Есть публичный `micro_asr.register_engine(name, cls)`, но если регистрацию не вызвать до создания движка по имени строки в `ASR`, `get_engine` его не увидит |
| `core/bins/micro_p_libs/micro_asr/engines/yandexv1.py:245-276` | Шлёт сырой PCM POST на `stt.api.cloud.yandex.net/speech/v1/stt:recognize` по **HTTPS** (`secure=True`) с заголовком `Authorization: Api-Key ...`, лимиты 30 с / 1 МБ, таймаут по умолчанию 15 с, 1 сетевой ретрай. Пустой `result` трактует как шум (не ошибку) |
| `core/bins/micro_p_libs/micro_asr/net/http.py:41-62, 223-260` | Минимальный HTTP/1.1 POST **уже умеет `secure=False` и произвольный `port=`** (как и HTTPS), `Content-Length` и `chunked`. Нюанс: `build_request` делает `header_bytes + body` — на время запроса в куче живёт **копия тела PCM** (пиково около 2× размера записи + `bytearray` записи, обычно единицы МБ в 32-МБ куче — допустимо, но стоит знать) |
| `core/bins/micro_p_libs/micro_agent/modules/net.py:58-65` | Сетевой watchdog проверяет **наличие IP у Wi-Fi** (`lib_wifi.status().get("ip")`), а НЕ доступность интернета. Потеря WAN/интернета при живом IP в локальной сети **не вызывает `network_lost`** |
| `core/bins/micro_p_libs/micro_tts/engines/piper.py:15, 88-109` и `settings.py:80-92` | **Локальный Piper уже настроен по сети:** `engine="piper"`, `host="192.168.88.63"`, `port=5000`, `sample_rate=22050`, `voice="ru_RU-ruslan-medium"`. Шлёт обычный HTTP без TLS (`secure=False`) JSON `POST /synthesize` → декодирует WAV PCM `s16le` и проверяет частоту 22050 Гц. Контракт проверен тестом `core/tests/test_piper_tts.py` |

Дополнительные важные следствия текущей архитектуры:

- **Блокировки:** `micro_agent` работает в одном потоке без потоков (`micro_agent/README.md:179-183`): на время `ASR.listen()` + HTTP-запроса блокируется главный цикл (кнопки кроме обработанных в callback `cancel` не опрашиваются, UI-команды ждут). Кнопка `circle` отменяет запись через `cancel` **только во время захвата с микрофона** (`asr.py:251`). Во время самого HTTP-запроса `engine.recognize()` отмена `cancel` **не вызывается** — если сервер завис, агент прождёт до HTTP-таймаута. Поэтому для сетевого ASR на LAN нужен короткий, разумный таймаут (например 5–10 с, настраиваемый).
- **Смена движка через конфиг:** если новый движок добавить в реестр `micro_asr` и переключить в `/home/a_settings.ini` `engine=...`, `Speech.open()` подхватит его при старте агента. Обратная совместимость с `yandexv1` при этом сохраняется — можно вернуть строку конфига и перезапустить агент.
- **Настройки `host`/`port` в `settings.py`:** `Settings._validate()` проверяет только ключи, перечисленные в `INT_KEYS`/`FLOAT_KEYS`/`CHOICES`/`BOOL_KEYS` (`settings.py:288-315`), а неизвестные ключи файла `a_settings.ini` остаются в `sections` и доступны через `settings.get(...)`. Однако `Settings.save()` / `set()` и валидацию аккуратнее не ломать — правильный путь добавить `host` и `port` в `DEFAULTS["asr"]` и `("asr", "port"): (1, 65535)` в `INT_KEYS` по образцу `[tts]`.
- **Упаковка и целостность:** список файлов `micro_p_libs` фиксируется в `core/bins/micro_p_libs/SHA256SUMS` (там перечислены все `.py` и `.so` `micro_asr`), размер пакета в `core/bins/README.md` сейчас указан `156K`. Новый файл движка и изменённые `.py` потребуют обновления `SHA256SUMS` и запуска тестов (в т.ч. `core/tests/test_fwpatch_patches.py`). Это план для будущей задачи, сейчас ничего из этого не выполнялось.

### 7.2 Можно ли поставить TinyASR прямо на колонку (локально на MicroPython)?

Короткий ответ: **технически на уровне процессора ARM64 бинарь собрать можно, но в рамках ресурсов колонки и MicroPython-агента это непрактично и с высокой вероятностью приведёт к нехватке памяти и флеша.** Разберём количественно.

Исходные ограничения железа Капсулы Мини (для Amlogic-ревизии A113X, на которую рассчитаны `micro_hal`, `fw_io` и патчи проекта — см. `research/yajarvis-review.md`, раздел 5):

- 4× **ARM Cortex-A53 (ARMv8.0)** без `dotprod` и без `i8mm` → только NEON fallback ядра TinyASR;
- **256 МиБ DDR3 на всю систему**: ядро Linux, системные демоны, PulseAudio, `micro_ui`, `micro_player`, процесс `micro_ww` (тоже с нативными моделями через FFI) и процесс MicroPython агента с кучей **32 МиБ** (`micropython -X heapsize=32M`, `micro_agent/README.md:118`). Свободная куча MicroPython (`gc.mem_free()`) — это **не** свободная системная RAM;
- флеш NAND 256 МиБ с разделом данных **`data` логическим объёмом 81 264 640 Б (~77,5 МиБ) ЦЕЛИКОМ** (`core/fw_io/parts.py:16`), где уже лежат библиотеки в `/home/microp`, модели wake-word, кеш TTS и логи. Это логический размер раздела, а не свободное место;
- `micro_asr/bins/libc_mp3.so` в проекте — `ELF 64-bit ARM aarch64`: пользовательское окружение колонки 64-битное, ABI подходит по битности. MicroPython собран с `ffi` (`micro_agent/README.md:112`).

Сравнение требований TinyASR с этими ресурсами:

| Ресурс | Требование TinyASR (`en-ru-uk` + VAD) | Реальность на Капсуле Мини | Вердикт |
|---|---|---|---|
| Оперативная память | ~100–120 МиБ RSS на модель + ~2–3 МиБ аудиоокно (+ если грузить из памяти, ещё до ~38,6 МиБ буферов) | Вся DDR3 платы — 256 МиБ, уже занятая Linux, PulseAudio и демонами; куча агента ограничена 32 МиБ и не выделяется под чужой Rust-хип | Невозможно/крайне рискованно: голодание памяти и OOM-killer вместе с агентом, звуком или UI |
| Флеш (данные) | Несжатые `en-ru-uk.tzf` (36,5 МиБ) + `silero_vad.onnx` (2,1 МиБ) ≈ **38,6 МиБ** только весов (+ `.so` библиотеки, если FFI) | Весь логический раздел `data` ~77,5 МиБ **включая** уже установленные файлы | Съедает больше половины всего размера раздела данных; свободного места под несжатые копии почти наверняка нет |
| CPU и задержка | Пиковая скорость получена на флагманских ядрах с `i8mm`/`dotprod` | 4 слабых Cortex-A53 на NEON fallback, без замеров автора; полный `beam=4` проход по записи неизвестной длительности | Риск многосекундной паузы после фразы в блокирующем цикле агента |
| FFI / линковка | `Cargo.toml` строит только `staticlib` (`libtinyasr.a`), `cdylib` не задан, `panic="abort"`, рабочие потоки со spin | MicroPython `ffi` (`dlopen`) грузит динамические `.so`, а не `.a` | Надо отдельно собирать shared wrapper `.so` под glibc ядра VK, тащить/линковать Rust std и проверять совместимость версий glibc. Даже решив это, упираемся в RAM/флеш выше |

Дополнительная ловушка FFI даже если бы RAM хватило: библиотека хочет вход `float32` 16 кГц, а не `s16le` — перекладывание 2–25 с аудио в Python/MicroPython-массивы `float` через `ffi` стоило бы сотни килобайт/мегабайт кучи и CPU на самой колонке. Вывод однозначный: **на колонке TinyASR запускать не стоит; правильное место для него в нашей системе — внешний сервер в LAN.**

---

## 8. ASR и TTS: почему они взаимодополняются (а не заменяют друг друга)

В голосовом ассистенте это **два противоположных направления одного аудиотракта**, и проект уже разделяет их на два независимых пакета:

1. **ASR — Automatic Speech Recognition (автоматическое распознавание речи, Speech-to-Text).**
   - Вход: акустическая речь человека с микрофона (в нашем случае PCM `s16le` 16 кГц).
   - Выход: текст вопроса или команды (`"включи радио"`).
   - В проекте это пакет **`micro_asr`** (движки `yandexv1`, `fake`), который вызывается из `Speech.capture()` в `micro_agent`.
   - Без ASR колонка не понимает слов пользователя — только слышит ключевую фразу (`micro_ww`).
2. **TTS — Text-to-Speech (синтез речи, Text-to-Speech).**
   - Вход: готовый текст ответа (результат LLM или заранее заданная фраза подтверждения команды).
   - Выход: акустическая речь, воспроизводимая в динамик (WAV/PCM).
   - В проекте это пакет **`micro_tts`**; сейчас используется **Piper** (`engine="piper"`) на внешнем сервере `192.168.88.63:5000`.

То есть Piper **заменяет/дополняет TTS** (в сторону синтеза голоса ассистента), но никак не умеет и не должен распознавать речь пользователя — поэтому сейчас, даже с локальным Piper, голосовой вопрос всё равно уходит **в облако Yandex SpeechKit** (`yandexv1`) и требует `YANDEX_API` (`micro_agent/README.md:122-126`). TinyASR закрывает **обратное направление — вход вопроса (ASR)**.

Полный цикл ассистента выглядит так:

```text
Голос человека
   → [на колонке: micro_ww, пробуждение по слову]
   → [на колонке: запись PCM 16 кГц + dB-VAD в micro_asr]
   → ASR (Speech-to-Text)        ← TinyASR (в облаке сейчас Yandex SpeechKit)
   → текст вопроса
   → быстрые команды / LLM       ← micro_agent.commands или micro_llm (по OAI_LLM_URL)
   → текст ответа
   → TTS (Text-to-Speech)        ← Piper (уже локальный сервис 192.168.88.63:5000)
   → воспроизведение звука в динамик колонки
```

Почему размещение TinyASR рядом с Piper на одном сервере логично:

- Оба сервиса решают **зеркальные задачи распознавания/синтеза речи** и оба нагружают в основном **CPU** (TinyASR строго CPU-only; Piper тоже обычно работает на CPU). Для них естественно жить на одном домашнем сервере/мини-ПК/мощной SBC в LAN.
- **Время их максимальной нагрузки в простом диалоге почти не пересекается:** сначала идёт ASR (распознаём фразу), затем LLM (ждём текст, CPU аудиосервера свободен), и только потом TTS (синтезируем ответ). Синхронный цикл агента сейчас и так последовательный — значит в обычном режиме TinyASR и Piper редко нагружают процессор одновременно. Исключение — перебивание ответа (barge-in), когда агент одновременно договаривает/обрывает TTS и начинает слушать, но TTS в этот момент уже останавливается.
- **Ни ASR, ни TTS не обязаны жить в одном процессе.** Их правильнее держать **отдельными сетевыми сервисами с разными портами** на одном хосте `192.168.88.63` — ровно так, как в самом проекте рядом существуют `micro_ui` (UDP 8766), `micro_player` (TCP 8767) и `micro_server` (8080).

Что даёт связка вместе, а что ещё зависит от внешнего мира:

- **Wake word (`micro_ww`) остаётся на колонке обязательно.** Не стоит стримить микрофон 24/7 на сервер ради TinyASR: это расходует Wi-Fi, мешает жизненному циклу микрофона и не даёт экономии — крошечная модель ключевого слова уже эффективно работает локально.
- **Облако Yandex исчезает целиком:** если включить ASR через LAN TinyASR и уже настроенный `tts=piper`, ключ `YANDEX_API` в `/home/.env` становится **не нужен вообще** ни для распознавания, ни для озвучки. Голос и команды остаются внутри домашней сети, не платится квота SpeechKit и не нужен HTTPS-handshake/TLS-память на колонке при каждой реплике.
- **При пропадании интернета (WAN):** `micro_agent` не падает в `network_lost` только из-за пропадания интернета, потому что `Network._check` проверяет наличие IP на Wi-Fi (`modules/net.py:58-65`). Пока колонка держит локальный IP и видит `192.168.88.63` в LAN, продолжат работать: пробуждение, локальное ASR, **прямые локальные команды** (`commands/` — громкость, Bluetooth, дата, смайлы, автояркость) и **локальный Piper TTS**. А вот вопросы, уходящие в `micro_llm` на облачный `OAI_LLM_URL`, без интернета не ответят (если нужен полностью автономный от интернета ассистент, LLM тоже надо поднять локально в LAN — `OpenAiEngine` уже поддерживает произвольный `OAI_LLM_URL` и OpenAI-совместимый endpoint).

---

## 9. Конкретная схема размещения TinyASR рядом с Piper на `192.168.88.63`

### 9.1 Разделение по портам и процессам

- На `192.168.88.63` уже слушает **Piper на TCP порту 5000** (`POST /synthesize`, клиент в `micro_tts/engines/piper.py`).
- **TinyASR поднимается отдельным процессом/сервисом на другом порту — например `5001`** (или `8000`, если 5001 занят; проверить `ss -ltnp` на сервере).
  - Не смешивать пути на одном порту вручную и не менять порт Piper. Если очень хочется иметь один порт — можно позже поставить перед обоими `nginx`/`caddy` с разными URL-префиксами, но на этапе интеграции это лишнее звено отказа: два разных порта проще, прозрачнее в `ss` и не требуют настройки прокси.
- **Доступ по сети:** сервер TinyASR должен слушать не только `127.0.0.1` (иначе колонка из Wi-Fi не достучится!), а адрес LAN-интерфейса (или `0.0.0.0` с ограничением файрволом на подсеть `192.168.88.0/24`). Уровень безопасности аналогичен текущему Piper: HTTP без TLS и без токена внутри доверенного домашнего LAN — приемлем, но выставлять такой порт наружу через роутер нельзя. При желании движок на колонке легко поддерживает дополнительный статический заголовок (например общий секретный токен) — `http.py` принимает произвольные `headers`.

### 9.2 Требования к серверу `192.168.88.63`

- **Архитектура:** Linux x86_64 (проще всего) или ARM64 (TinyASR нативно поддерживает aarch64; если это Raspberry Pi 5 Cortex-A76 — есть `dotprod`, будет быстрее; если Pi 4 Cortex-A72 — тоже ARMv8.0 без `dotprod`, как и A53, только быстрее по ядрам, но для полноценного сервера подойдёт).
- **CPU и потоки:** 2–4 выделенных потока под TinyASR. При старте вызвать `models.set_threads(N)` (в C — `tinyasr_set_threads(m, N)`). Если сервер одновременно слабый и Piper в момент перебивания синтезирует длинный ответ, можно развести сервисы по разным ядрам через `CPUAffinity=` в systemd unit или `taskset` (например Piper на ядра 0–1, TinyASR на 2–3), чтобы их пики не сталкивались.
- **RAM:** модель одна загружается один раз (~100–120 МиБ заявлено), плюс служебные буферы и код — с запасом хватит 512 МБ свободной RAM на процесс (комфортно — 1 ГБ свободной памяти на машине с учётом ОС и Piper).
- **Диск:** ~41 МиБ под несжатые `en-ru-uk.tzf` (36,5 МиБ) и `silero_vad.onnx` (2,1 МиБ) + исполняемый файл сервера. `tinylid` и `tinypar` не ставить.
- **Автозапуск и надзор:** systemd unit с `Restart=always` (или supervisor-скрипт с перезапуском и логом — по аналогии с `S99micro_agent.sh`, который используется на колонке: `micro_agent/README.md:167-176`). Важно запускать `load_file` **один раз при старте демона**, а не в каждом HTTP-запросе.

### 9.3 Контракт HTTP между `micro_asr` и сервером TinyASR

Лучше сделать **простой бинарный контракт под существующий транспорт `micro_asr`**, а не OpenAI-совместимый multipart:

- **Запрос от колонки:** `POST /transcribe?lang=ru HTTP/1.1`
  - заголовки: `Content-Type: application/octet-stream` (и `Host`, `Content-Length` — их уже ставит `micro_asr.net.http.build_request`);
  - тело: **необработанный PCM `s16le` моно 16 кГц** — ровно тот `bytes`, который `micro_asr` уже получает из `MicroHalMic` после `audio.prepare` и передаёт в `engine.recognize(pcm)`.
- **Обработка на сервере:**
  - прочитать тело целиком (ограничить размер, например 1 МБ = до 32 с при 16 кГц — достаточно с запасом для нашего `max_utterance=25`);
  - перевести `s16le` в `float32` `[-1, 1]` на сервере;
  - прогнать **режим записанного файла `Transcription`** (`Transcription::new(&models, "ru", beam)`), т.к. аудио уже записано целиком, а текущий `Engine` в `micro_asr` не стримит;
  - склеить `Word.text` в строку и вернуть JSON.
- **Ответ сервера:** `200 OK`, `Content-Type: application/json`, тело `{"result": "распознанный текст"}` (для тишины/пустого результата — `{"result": ""}` со статусом 200).
  - Почему поле `result`: точно так отвечает Yandex SpeechKit v1, и логика проверки ответа в нашем будущем движке получается идентичной `YandexV1Engine._result` (`yandexv1.py:216-228`) — пустая строка считается шумом, а не ошибкой.
- **Ошибки сервера:** HTTP `400` (битый размер/параметр `lang`), `500`/`503` (ошибка движка) с коротким текстовым телом → клиентский движок поднимает `AsrError("TinyASR: HTTP ...")`, и штатный обработчик ошибок `micro_asr` / `Speech.capture` (`speech.py:268-275`) переводит это в `AgentError("распознавание: ...")` так же, как сейчас при ошибке Yandex.

Почему такой контракт лучше OpenAI-совместимого `/v1/audio/transcriptions`:

- Не нужно генерировать на MicroPython `multipart/form-data` boundary-ы и собирать WAV-заголовок — экономится код и лишние копии буфера в 32-МБ куче.
- Не нужен `ffmpeg` на сервере (тело — уже чистый PCM 16 кГц, его не надо перекодировать).
- Модель живёт в памяти постоянно, ответ не зависит от перезапуска CLI на каждый запрос.

### 9.4 Что потребуется изменить в проекте (план — сейчас код НЕ менялся)

Чтобы вся текущая механика записи, VAD и кнопок продолжила работать без переписывания `micro_asr`, достаточно следующего объёма (оценка архитектуры по прочитанным файлам):

1. **Новый модуль движка `core/bins/micro_p_libs/micro_asr/engines/tinyasr.py`** (HTTP-клиент к LAN-серверу; по интерфейсу наследник `Engine` из `engines/base.py`):
   - `name = "tinyasr"`, `capabilities()` → `{"stream": False, "languages": True}`, `format()` → `AudioFormat(16000)`;
   - `open(language=None, sample_rate=16000, host="192.168.88.63", port=5001, timeout=8.0, **options)`:
     - проверить `sample_rate == 16000` (наша внутренняя частота и так 16000);
     - нормализовать язык: `lang = (language or "ru-RU").split("-")[0]` → получится `"ru"`. Это изящно решает проблему, что `Speech._make_asr` сейчас передаёт в `ASR` язык `None` → `Config` ставит `"ru-RU"`, а TinyASR v10 принимает только `"ru"`;
     - проверить `port` (1..65535) и `timeout` (например 1..60 с, дефолт ~8 с, чтобы зависший сервер не вешал агента надолго);
   - `recognize(pcm)`: `http.post(self.host, "/transcribe?lang=" + self.lang, pcm, headers={"Content-Type": "application/octet-stream"}, timeout=self.timeout, secure=False, port=self.port)`, разобрать JSON UTF-8, вернуть `result.strip()` при `status == 200`, иначе `AsrError` (сетевые ошибки из `http.py` уже приходят как `AsrError("сеть: ...")`). Можно оставить 0 ретраев (по умолчанию быстрее вернуть «не расслышал»/ошибку, чем удваивать паузу) или 1 короткий ретрай — решить по стендовым тестам Wi-Fi.
2. **Регистрация в `micro_asr/engines/registry.py`:** добавить ленивую регистрацию `register_engine("tinyasr", TinyasrEngine)` внутрь `_load_builtins()` рядом с `fake` и `yandexv1` (`registry.py:34-44`). Тогда `ASR(engine="tinyasr")` найдёт его без сторонних вызовов `register_engine` в рантайме.
3. **Проброс `host`/`port` из `micro_agent` (малый, но обязательный патч, если не хардкодить IP в движке):**
   - Сейчас `Speech._make_asr()` (`speech.py:134-137`) передаёт в `ASR(...)` только `engine` и `mic`. Хардкодить IP сервера только дефолтом внутри `tinyasr.py` работает без правок `micro_agent`, но менять IP без правки файла нельзя. Чище — повторить уже работающую схему Piper:
     - в `settings.py` добавить в `DEFAULTS["asr"]` ключи `"host": "192.168.88.63"`, `"port": "5001"` (и при желании `"timeout_ms"`) и в `INT_KEYS` — `("asr", "port"): (1, 65535)`;
     - в `agent.py` сделать `build_asr_options(settings)` по образцу существующей `build_tts_options` (`agent.py:1073`, которая для TTS передаёт `options=` в `main()` — строка 1354) и передать в `Speech(..., asr_options=...)`;
     - в `Speech.__init__` принять `asr_options=None`, сохранить `self.asr_options`, а в `_make_asr()` передать в `ASR(..., engine_options=self.asr_options)`.
4. **Конфигурация на колонке (`/home/a_settings.ini`):**

   ```ini
   [asr]
   engine=tinyasr
   host=192.168.88.63
   port=5001
   ```

   - Облачный ключ `YANDEX_API` после переключения и с `tts=piper` больше не требуется. Оставить `yandexv1` можно как мгновенный запасной путь (поменять одну строку в `a_settings.ini` и перезапустить `/etc/init.d/S99micro_agent.sh restart`).
   - Безопаснее **не менять** кодовый `DEFAULT_ASR_ENGINE` и `DEFAULTS["asr"]["engine"]` на этапе тестов: тогда существующие установки и тесты по умолчанию не сломаются, а новый движок включается явно конфигом. В `core/tests/test_agent_dialog.py:14` сейчас напрямую импортируется `YandexV1Engine` — стоит прогнать весь `unittest` после правок.
5. **Пороговый VAD остаётся на колонке (важное ограничение, о котором легко забыть):**
   - Из-за того, что `micro_asr.ASR.listen()` пишет звук сначала в буфер и вызывает `engine.recognize(pcm)` только в конце записи, **потоковый режим TinyASR, его Silero VAD и его end-of-turn голова в этом варианте интеграции фактически не используются для определения момента окончания фразы**. Конец фразы по-прежнему решает простой dB-порог `SpeechDetector` на колонке по `threshold_db=-55` и `silence=1.5` с из `settings.py` (пауза 1,5 с до старта ASR-запроса!).
   - На сервере VAD TinyASR лишь участвует в нарезке записанного PCM на куски для full-context прохода.
   - Это означает два практических следствия:
     1. Задержка отклика будет складываться из `silence` (сейчас 1,5 с тишины до конца записи — можно подобрать, например 1,0–1,2 с, тестируя на обрывах фраз) + сетевой запрос LAN + инференс на сервере.
     2. Если позже захочется использовать главную фишку TinyASR — стриминг, частичные результаты и умный конец фразы по смыслу (`eou`) — этого уже недостаточно: потребуется дорабатывать `micro_asr` и интерфейс `Engine`, чтобы передавать чанки PCM движку **во время** записи, а не только одним буфером после неё. Для первой интеграции делать это не нужно — простой `POST` после записи значительно надёжнее и проще отлаживается.
   - Также в режиме `Transcription` стоит сравнить `beam=1` и `beam=4` (заложить `beam` опциональным параметром в запрос/движок): на коротких командах (`beam=1`, greedy full-context) сервер может отвечать быстрее почти без потери точности, а `beam=4` оставить настройкой для сложных фраз. Поле `context`/`context biasing` тоже можно позже проверить для сложных имён станций/команд.

### 9.5 Как проверить перед внедрением (рекомендуемый порядок эксперимента)

1. **Стенд на сервере `192.168.88.63` без правок прошивки колонки:**
   - собрать закреплённый Apache-коммит `c2e03f2`, распаковать `en-ru-uk.tzf` и `silero_vad.onnx`, написать минимальный HTTP-сервер на `0.0.0.0:5001` с контрактом из п. 9.3 (одна загрузка `Models::load_file` при старте, `set_threads(4)` или `2` под число ядер сервера);
   - проверить локально `curl -X POST --data-binary @test.pcm "http://127.0.0.1:5001/transcribe?lang=ru"` и затем по LAN с другой машины (`curl` к `http://192.168.88.63:5001/...`), убедиться в отсутствии конфликта с портом Piper 5000 (`ss -ltnp`).
2. **Замер задержки и сравнение с Yandex на реальных фразах колонки:**
   - записать 30–50 характерных фраз через микрофонный тракт колонки (те же команды, что в `micro_agent`: «громче», «включи радио», «какой сегодня день», имена станций, расстояние 1–3 м, с фоновым шумом и без) в PCM 16 кГц `s16le` (например временным скриптом через `micro_asr.capture` с сохранением или `parec` по источнику `mics` с `--no-remap`, см. замечания про `mics` в `research/yajarvis-review.md`);
   - прогнать одни и те же файлы через действующий `yandexv1` и через новый сервер (`beam=1` и `beam=4`), считая не только WER, но и **попадание в существующие команды `micro_agent.commands`** (это то, что влияет на UX быстрых команд без LLM);
   - замерить время ответа сервера на репликах 1–5 с и пиковый RSS процесса (`ps`/`/proc/<pid>/status`) при параллельной работе Piper.
3. **Оценка результата:** внедрять новый движок в `micro_asr` имеет смысл только если на реальном микрофонном потоке Капсулы русские команды распознаются сопоставимо с `yandexv1` (или лучше для локальных команд) и сервер укладывается в комфортную добавочную задержку (ориентир — порядка сотен миллисекунд на 2–3 с фразы на нормальном x86-сервере, чтобы суммарно не проигрывать облачному Yandex из-за накладных расходов).

---

## 10. Сводный вердикт и непроверенные моменты

- **TinyASR** — реальный проект Telegram (веса на верифицированном HF `TelegramMessenger`, встроен как сабмодуль и JNI в официальный `Telegram-Android` для диктовки), разработанный Dmytro Karaush. Это библиотека на Rust (zero crate dependencies) и 38 квантованных языковых паков в собственном контейнере `.tzf` (INT4 `4g64` с INT8 decoder/joiner/embeddings). Русский есть в паке `en-ru-uk` (`31,85 МиБ` в gzip, `36,49 МиБ` распакованного `.tzf`, языковой код `"ru"`). Не путать со старым `jamesparsloe/tinyasr` или сторонним PyPI-пакетом `tinyasr`.
- **Лицензия с 29.12.2026 12:33 UTC — Apache-2.0** (коммит `ded454fb`), и для кода, и для моделей; упоминания GPL-3.0 в статьях относятся к предыдущим дням. Однако на crates.io до сих пор лежит `tinyasr 0.1.0` под **GPL-3.0-or-later** с версией API 9 — брать код надо из git по закреплённому коммиту. Веса и Silero VAD сопровождаются условиями источников (YODAS v3 CC BY 3.0, Silero VAD MIT).
- **Русский на бумаге хорош для ~32 МиБ модели:** 5,11% WER FLEURS, 6,16–7,58% на Common Voice, но на GOLOS (crowd) уже 16,69% WER, а большие модели (GigaAM Multi v2, Whisper Large v3) заметно точнее при весе в 40–90 раз больше. Результатов на дальнем поле микрофонного массива Капсулы в бенчмарке нет.
- **На саму колонку с 32 МБ кучей MicroPython TinyASR ставить не следует:** требуемые ей ~100–120 МиБ RAM, ~38,6 МиБ несжатых файлов весов и SIMD-профиль (без `i8mm`/`dotprod` на Cortex-A53) плохо сочетаются с платой на 256 МиБ DDR3, разделом `data` ~77,5 МиБ и блокирующим однопоточным агентом; штатный билд даёт только `.a`, а не `.so`.
- **Оптимальный путь — сетевой сервис TinyASR рядом с Piper на `192.168.88.63`, но на отдельном порту (например 5001 вместо Piper'овского 5000),** с моделью, загруженной в память один раз, и простым бинарным HTTP-POST контрактом под уже существующий `micro_asr.net.http` (`secure=False`). Это убирает зависимость ASR от облака Яндекса и делает аудиовход + аудиовыход локальными в LAN. ASR (распознавание вопроса) и TTS (синтез ответа, Piper) взаимодополняют друг друга в одном цикле агента. Полная автономность без интернета при этом дополнительно зависит от того, локальный ли LLM указан в `OAI_LLM_URL`.
- **Непроверенное (требует стенда, а не чтения кода):**
  - реальная скорость NEON fallback на Cortex-A53 (нам она не нужна, т.к. модель выносится на сервер, но автор её не публиковал);
  - реальное потребление RSS (заявленные ~100–120 МиБ не замерялись нами);
  - точная аппаратная среда хоста `192.168.88.63` (какой CPU/сколько ядер и RAM, насколько Piper нагружает процессор — в репозитории известен только адрес `192.168.88.63:5000` и формат `/synthesize`);
  - какой моно-сигнал отдаёт источник `mics` на конкретной колонке на расстоянии и как себя ведут текущие пороги VAD (`threshold_db=-55`, `silence=1.5`) с распознавателем TinyASR;
  - поведение на старых версиях glibc веб/серверного хоста при статической линковке Rust `libtinyasr.a` (для `libtinyasr.a` на сервере это решается сборкой на самом сервере, а не переносом чужого бинаря с колонки).
