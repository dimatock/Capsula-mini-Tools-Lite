# Как проверить «Морти» поверх радио

Инструкция для агента, который проверяет ветку `wake-word-over-music`.
Файл временный: удалить его перед слиянием в `main`.

## Что изменилось

Пока включено радио, ключевая фраза слушается не с обычного моно `mics`,
а так, как задано в `[ww] music_mic`:

| Значение | Что это |
|---|---|
| `speex` (по умолчанию) | заводское эхоподавление колонки |
| `front_rear` | передние микрофоны минус задние |
| `mono` | как раньше |

Без радио всё по-старому. Код: `micro_agent/modules/speech.py`
(`set_music`, `_ww_mic`), `micro_ww/spatial.py`, вызов - в
`Agent._poll_keyword`. Как устроен `speex`, описано в
`core/bins/micro_p_libs/micro_ww/README.md`.

**На живой колонке не проверено ничего.** Главный вопрос: слышит ли
`speex` модель владельца `20261228135801_Морти` (порог 0.95, окно 8). В
README есть старая запись, что `speex` на первом замере не узнал фразу
из-за тихого сигнала.

## Ограничения

- Не запускать `write_lite.py` и `fw_io write`: они пишут память колонки.
- Не выводить `/home/.env` и `core/bins/config/example.env`: там ключи.
- Не менять `/home/system.txt`, модель и порог без согласия владельца.
- Нет доступа к колонке - не подбирать адреса, а дать владельцу команды
  из этого файла и попросить вывод.
- Записи с микрофонов не коммитить и никуда не отправлять.

## 1. Проверка без колонки

```sh
git fetch origin && git switch wake-word-over-music
python3 -B core/tests/test_ww_music.py
python3 -B -m unittest discover -s core/tests
(cd core/bins/micro_p_libs && sha256sum -c SHA256SUMS | grep -v ': OK$')
```

Ожидается: первый набор проходит, во втором без `pyusb` падает только
`test_fw_io` (11), проверка сумм ничего не печатает. Переключение источников и
запасной переход на моно уже проверены на MicroPython колонки под qemu.

## 2. Установка

Команды запускать из корня репозитория. IP колонки взять у владельца,
вход описан в `STEPS.md`.

```sh
SPK=capsula@IP_КОЛОНКИ
PKGS="micro_agent micro_llm micro_asr micro_ww micro_memory micro_weather micro_tts"

ssh -p 2222 $SPK "tar cf - -C /home/microp $PKGS" > ~/capsula-backup.tar
ssh -p 2222 $SPK 'cat /home/a_settings.ini' > ~/a_settings.backup.ini
tar tf ~/capsula-backup.tar | grep -c .
grep -E '^(mic_source|model|threshold|window|music_mic)' ~/a_settings.backup.ini
```

Идти дальше, только если в копии есть файлы (число больше нуля) и
`mic_source=mics`: с другим источником `music_mic` не действует.
Строки `music_mic` в старом файле нет, тогда берётся `speex`.

Установить. Папка с моделями исключена, чтобы не задеть модель владельца:

```sh
COPYFILE_DISABLE=1 tar cf - --format=ustar --exclude='micro_ww/models' \
  -C core/bins/micro_p_libs $(echo $PKGS) |
  ssh -p 2222 $SPK '/etc/init.d/S99micro_agent.sh stop; tar xf - -C /home/microp; /etc/init.d/S99micro_agent.sh start'
```

Пакеты ставить вместе: `micro_agent` использует новые функции `micro_ww`.

Через 15 секунд проверить запуск:

```sh
ssh -p 2222 $SPK 'cd /home/microp/logs; F=$(ls -t *-agent.log | head -n 1); grep -E "WW threshold|settings:|READY|ERROR" $F'
```

Ожидается строка `WW threshold 0.95 window 8 … music_mic speex` и `READY`.

## 3. Проверка на колонке

Журнал во время проверки (после смены файла журнала запустить заново):

```sh
ssh -p 2222 $SPK 'cd /home/microp/logs; tail -f $(ls -t *-agent.log | head -n 1)' | grep --line-buffered -E "WW mic|WAKE|RADIO|COMMAND|ERROR|DIALOG"
```

Между попытками ждать, пока радио снова заиграет.

| № | Что сделать | Ожидается |
|---|---|---|
| 1 | «Морти» 10 раз в тишине | `WAKE`; записать число из 10 |
| 2 | «Морти, включи радио» | радио играет, в журнале `WW mic speex` |
| 3 | «Морти» 10 раз под радио спереди, 2-3 м, обычная громкость | `WAKE`, радио встаёт на паузу |
| 4 | То же сбоку, сзади и на большой громкости | записать число `WAKE` из 10 |
| 5 | После «Морти» задать вопрос | ответ голосом, потом радио продолжается |
| 6 | 15 минут радио с речью, молчать | `WAKE` нет |
| 7 | «Морти, выключи радио» | в журнале `WW mic mono`, «Морти» срабатывает как в пункте 1 |

Проверка провалена, если:

- `WW mic speex failed: …`, затем `WW mic mono` - источник не открылся, до
  остановки радио слушается моно; записать строку дословно;
- `WW mic speex` есть, а `WAKE` нет - перейти к шагу 4;
- радио заикается или обрывается - посмотреть нагрузку: `top` на колонке.

## 4. Если `speex` не слышит

Есть ли источник:

```sh
ssh -p 2222 $SPK 'for S in /run/user/*/pulse/native /tmp/pulse-*/native; do [ -S $S ] && PULSE_SERVER=unix:$S pactl list short sources; done'
```

Должны быть `speex`, `mics` и `mics_loopback`.

Сравнить с `front_rear`. На колонке нет `sed`, поэтому файл править у
себя. Агент сам сохраняет настройки, поэтому на время замены он остановлен:

```sh
ssh -p 2222 $SPK '/etc/init.d/S99micro_agent.sh stop'
ssh -p 2222 $SPK 'cat /home/a_settings.ini' > /tmp/a_settings.ini
```

В `/tmp/a_settings.ini` в секции `[ww]` поставить `music_mic=front_rear`
(строки нет - добавить) и вернуть файл:

```sh
ssh -p 2222 $SPK 'cat > /home/a_settings.ini && /etc/init.d/S99micro_agent.sh start' < /tmp/a_settings.ini
```

Повторить пункты 3, 4 и 6. Если `front_rear` слышит заметно лучше,
предложить владельцу сменить значение по умолчанию. Если не слышат оба,
следующий шаг - обучить модель на записях под радио, а не снижать порог.

## 5. Откат

Возвращает прежние пакеты и настройки. Новый файл `micro_ww/spatial.py`
останется, старая версия его не использует.

```sh
ssh -p 2222 $SPK '/etc/init.d/S99micro_agent.sh stop; tar xf - -C /home/microp' < ~/capsula-backup.tar
ssh -p 2222 $SPK 'cat > /home/a_settings.ini && /etc/init.d/S99micro_agent.sh start' < ~/a_settings.backup.ini
```

## Результат проверки 2026-12-28: не пройдена

Проверен коммит `abfdf03374036ae20c63bf20349fdbbb188821ab`.
Локально прошли все 384 теста и `sha256sum -c SHA256SUMS`. На колонке
контрольные суммы всех изменённых runtime-файлов совпали с веткой;
`micro_agent` 0.1.55, `micro_ww` 0.1.3. Модель владельца не менялась.

После установки агент достиг `READY`, но PulseAudio был недоступен и в
журнале повторялось `AGENT ERROR ключевое слово: микрофон: микрофоны:
Connection refused`. Владелец перезапустил звуковой сервер, затем агент
был перезапущен. В журнале `20261228-213739-agent.log` появился `READY`,
ошибок микрофона больше не было.

Дальше владелец несколько раз произнёс «Морти» в тишине: срабатываний нет.
В журнале нет ни `WAKE`, ни `WW mic speex`, ни `COMMAND`; точное число
попыток не записано. В это время `mics` был `RUNNING`, а `speex` —
`SUSPENDED`, то есть проверялся обычный источник без радио. Настройки:
`mic_source=mics`, модель `20261228135801_Морти`, порог 0.95, окно 8.

Вывод: базовое распознавание ключевой фразы на этой установке не работает,
поэтому проверка остановлена до пункта с радио. Переключение на `speex`,
распознавание под музыкой, ложные срабатывания, `front_rear` и нагрузка не
проверялись. Следующий шаг — сначала восстановить или диагностировать обычный
`mono` на той же модели, не снижая порог.

## Что записать в результат

- коммит, который проверяли, и значение `music_mic`;
- сколько `WAKE` из 10: в тишине, под радио спереди, сбоку, сзади, громко;
- ложные `WAKE` за 15 минут радио;
- строки `failed` и `ERROR` из журнала дословно;
- что не проверялось.
