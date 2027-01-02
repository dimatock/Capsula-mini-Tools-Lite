# micro_p_libs: библиотеки MicroPython для колонки

Комплект из 14 библиотек для MicroPython на VK Капсуле Мини. Патч
`mplibs` кладёт их в `/home/microp`, после чего на колонке работают
голосовой помощник, радио и плеер, дисплей и кольцо, управление
железом.

## Что умеет комплект

- **Голосовой помощник.** Локальная фраза-активация, распознавание
  речи, ответы через LLM и озвучка.
- **Радио и музыка.** Каталог станций из m3u, поиск, последняя
  станция, исключение станций, плеер отдельным процессом.
- **«Моя волна» и песни по названию.** Персональный поток и поиск Яндекс
  Музыки по подписке Плюс.
- **Дисплей и кольцо.** Часы, дата, смайлы, яркость, спектр музыки.
- **Железо.** Дисплей, кольцо, кнопки, датчик света, микрофоны, звук,
  Bluetooth и Wi-Fi.
- **Управление с компьютера.** Команда `capsulactl`: колонка как
  микрофон, состояние, журналы.
- **Портал.** Небольшая веб-страница состояния и JSON `/api/status`.

## Состав

| Пакет | Версия | Что делает |
|---|---:|---|
| [`micro_hal`](micro_hal/README.md) | 0.2.6 | доступ к железу: дисплей, кольцо, кнопки, свет, NTP, громкость, микрофоны, динамик, Bluetooth, Wi-Fi |
| [`micro_ww`](micro_ww/README.md) | 0.1.10 | локальное распознавание ключевой фразы без сети |
| [`micro_asr`](micro_asr/README.md) | 0.3.3 | распознавание речи через Yandex SpeechKit или TinyASR на колонке, запись с микрофона и отмена записи |
| [`micro_tts`](micro_tts/README.md) | 0.4.1 | синтез речи (Edge TTS), MP3-плеер и кэш |
| [`micro_llm`](micro_llm/README.md) | 0.1.7 | ответы через DeepSeek, OpenAI-совместимый сервис или `fake` |
| [`micro_ui`](micro_ui/README.md) | 0.4.2 | отдельный процесс дисплея и кольца: часы, смайлы, оверлеи, спектр музыки |
| [`micro_radio`](micro_radio/README.md) | 0.9.4 | каталог станций, поиск, выбор, исключение и недоступность станций |
| [`micro_player`](micro_player/README.md) | 0.18.0 | отдельный процесс плеера: потоки по URL, файлы, HLS, метаданные трека |
| [`micro_yawave`](micro_yawave/README.md) | 0.1.1 | «Моя волна» Яндекс Музыки: очередь треков, ссылки и вход в аккаунт |
| [`micro_agent`](micro_agent/README.md) | 0.1.69 | помощник: связывает ключевое слово, вопрос, ответ, радио, кнопки и настройки |
| `micro_memory` | - | долговременная память помощника через REST API memd |
| `micro_weather` | - | погода для LLM через Open-Meteo |
| [`micro_server`](micro_server/README.md) | 0.1.0 | веб-страница состояния и JSON `/api/status` на `:8080` |
| [`micro_ctl`](micro_ctl/README.md) | 0.1.0 | команда `capsulactl` для Mac и Linux, сервер её установки на `:8090` |

## Что где применяется

### Помощник и радио

[micro_agent](micro_agent/README.md) слушает ключевое слово, передаёт
вопрос в `micro_asr`, получает ответ через `micro_llm`, озвучивает
через `micro_tts` и управляет дисплеем через `micro_ui`.

Радио работает так:

- `micro_radio` читает список m3u-источников из `/home/radio.txt`,
  ищет и выбирает станции;
- `micro_player` открывает поток и воспроизводит его отдельным
  процессом на `127.0.0.1:8767`;
- агент общается с плеером по UDP и говорит команды вроде «включи
  радио», «какое радио играет» и «какой трек играет».

### Дисплей и кольцо

[micro_ui](micro_ui/README.md) работает отдельным процессом на
`127.0.0.1:8766`. Он показывает часы, дату `ДД.ММ`, смайлы, громкость
и спектр музыки на кольце. Яркость дисплея и кольца можно менять
отдельно или общей командой.

### Железо

[micro_hal](micro_hal/README.md) - общий слой для работы с железом.
Внутри два вида модулей: `hal_*` отвечают за само железо, `lib_*` - за
логику поверх него. Остальные пакеты используют `micro_hal`, а не
обращаются к устройствам напрямую.

## Запуск на колонке

Патч `agentboot` ставит три init-скрипта в активный системный раздел:

- `S97micro_player.sh` - запускает плеер (`micro_player/service.py`);
- `S98micro_ui.sh` - запускает дисплей и кольцо
  (`micro_ui/main.py`);
- `S99micro_agent.sh` - запускает помощника (`micro_agent/agent.py`).

Скрипты работают в режиме supervisor: если сервис неожиданно
завершился, он перезапускается с паузой от 1 до 60 секунд. Для каждого
сервиса есть отдельный процесс ротации логов.

Скрипты лежат в системном разделе, поэтому они видны как
`/rom/etc/init.d/...` до подключения overlay. Их ставит патч
`agentboot` в `/rom/etc/init.d` активного раздела `system_a` или
`system_b`; копии в `/etc/init.d` нужны для ручного запуска и
остановки.

Порты для связи между процессами:

- `127.0.0.1:8766` (UDP) - дисплей и кольцо;
- `127.0.0.1:8767` (UDP) - плеер.

Наружу агент открывает `:8090` (TCP): оттуда компьютер скачивает
`capsulactl`.

## Настройки и файлы в `/home`

- `/home/.env` - ключи `YANDEX_API`, `OAI_LLM_API`, `OAI_LLM_URL`,
  `OAI_LLM_MODEL`.
- `/home/system.txt` - системный промпт для LLM.
- `/home/a_settings.ini` - настройки помощника: фраза-активация, ASR,
  TTS, яркость, кнопки, радио и плеер.
- `/home/radio.txt` - список m3u-источников радио.
- `/home/radio_state.json` - последняя станция.
- `/home/radio_unavailable.json` - станции, которые не запустились.
- `/home/radio_excluded.json` - исключённые станции.
- `/home/yandex_music_token` - вход в Яндекс Музыку, создаёт
  `micro_yawave.login`.
- `/home/microp/logs/` - логи сервисов и их supervisor.

Шаблоны `.env`, `system.txt`, `a_settings.ini` и `radio.txt` лежат в
`core/bins/config/`. Патч `agentcfg` кладёт их в `/home` только если
таких файлов ещё нет.

## Куда ставится на плате

`/home` на колонке - симлинк на `/data/permanent/home`. Патч `mplibs`
кладёт комплект в `/home/microp`:

```text
/home/microp/micro_hal/          пакет + примеры + bins
/home/microp/micro_tts/          пакет + bins
/home/microp/micro_asr/          пакет + bins
/home/microp/micro_server/       пакет + web
/home/microp/micro_ww/           пакет + bins + models
/home/microp/micro_ui/           пакет + bins
/home/microp/micro_agent/        пакет
/home/microp/micro_llm/          пакет
/home/microp/micro_radio/        пакет
/home/microp/micro_player/       пакет + bins
/home/microp/micro_yawave/       пакет
/home/microp/micro_ctl/          сервер установки + capsulactl
/home/microp/micro_memory/       пакет
/home/microp/micro_weather/      пакет
```

`/home/microp` уже входит в `MICROPYPATH`: переменная задаётся в
`/etc/init.d/S90dropbear`, в самом `adbd` и в
`/etc/profile.d/10-micropython.sh`.

## Установка вручную

С хоста, из этой папки (`IP` - адрес колонки):

```sh
tar -cf - micro_hal micro_tts micro_asr micro_server micro_ww \
    micro_ui micro_agent micro_llm micro_radio micro_player \
    micro_yawave micro_ctl micro_memory micro_weather \
    | ssh capsula@IP 'cd /home/microp && tar -xf - --overwrite'
```

Права и владелец:

```sh
ssh capsula@IP \
    'chown -R root:root /home/microp/micro_hal /home/microp/micro_tts \
     /home/microp/micro_asr /home/microp/micro_server /home/microp/micro_ww \
     /home/microp/micro_ui /home/microp/micro_agent /home/microp/micro_llm \
     /home/microp/micro_radio /home/microp/micro_player \
     /home/microp/micro_yawave /home/microp/micro_ctl \
     /home/microp/micro_memory /home/microp/micro_weather'
```

## Технические подробности

- Комплект собран для MicroPython на AArch64 с glibc 2.33.
- В пакетах с сишными библиотеками они лежат в `bins/`:
  - `micro_hal` - 4 `.so`;
  - `micro_tts` - `libc_edge.so`, `libc_mp3.so` и `edge_token`;
  - `micro_asr` - `libc_mp3.so`;
  - `micro_ui` - `libc_spectrum.so` и `spectrum_probe`;
  - `micro_ww` - `libc_ww.so`;
  - `micro_player` - `libc_player.so`, `libc_aac.so`, `libc_ogg.so`,
    `libc_opus.so`, `libc_flac.so`.
- `micro_ww` содержит девять моделей ключевых слов:
  `hey_jarvis`, `jarvis`, `алиса`, `домовой`, `кузя`, `окей_валера`,
  `стив`, `умка`, `эй_железяка`.
- Пакет `micro_ds` в комплект не входит и ставится отдельно.
- Предел кучи MicroPython задают init-скрипты через `-X heapsize=...`:
  32 МБ у `micro_agent` и `micro_player`, 16 МБ у `micro_ui`. Чтобы
  процесс не занимал её целиком, `main()` каждого сервиса и `log.py`
  включает сборку мусора после каждых `GC_THRESHOLD` байт.
- Если на колонке запущены `voice-agent` или старые сервисы, они могут
  занимать дисплей, кольцо, кнопки и микрофон - их нужно отключить.
- Патч `mplibs` меняет только файлы в `/home`, системный раздел не
  трогает.
