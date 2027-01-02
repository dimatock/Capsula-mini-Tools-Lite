# Как проверить `capsulactl`: ветка `usb-mic`

Инструкция для агента, который проверяет ветку на колонке и Mac. Файл
временный: удалить его перед слиянием в `main`. Результат записать в
`research/capsulactl-report.md`.

## Что проверяем

Колонка по адресу `http://IP:8090/install.sh` отдаёт установщик команды
`capsulactl`. Команда делает колонку микрофоном компьютера, показывает
состояние и журналы, перезапускает службы. Описание -
[README micro_ctl](core/bins/micro_p_libs/micro_ctl/README.md).

Проверено только в контейнерах с Linux. На колонке и настоящем Mac
`capsulactl` ещё не запускали, звук через BlackHole не проверяли.

## Кто что делает

**Агент:** установка, замеры, журналы, отчёт.

**Владелец**, дать ему одним списком:

1. Поставить программы и перезагрузить Mac, если их ещё нет:
   `brew install sox`, `brew install --cask blackhole-2ch`.
2. Один раз ввести пароль SSH: `~/.local/bin/capsulactl login` (раздел 3).
3. Разрешить терминалу доступ к микрофону, если macOS спросит.
4. Говорить с колонкой и слушать запись (разделы 4 и 5).
5. Подключить кабель и перезагрузить колонку (разделы 6 и 7).

## Ограничения

- Не запускать `write_lite.py` и `fw_io write`: они пишут память колонки.
- Не выводить `/home/.env`, `core/bins/config/example.env` и
  `~/.config/capsulactl/password`: там ключи и пароль.
- Не менять `/home/system.txt`, модели и пороги.
- Репозиторий открытый: IP, серийный номер (его печатает `adb devices`),
  записи голоса и посторонние разговоры в отчёт не писать и не коммитить.
- Нет доступа к колонке - не подбирать адреса, а дать владельцу команды из
  этого файла и попросить вывод.

## 1. Проверка без колонки

```sh
git fetch origin && git switch usb-mic && git pull --ff-only
python3 -B -m unittest discover -s core/tests
(cd core/bins/micro_p_libs && shasum -a 256 -c SHA256SUMS | grep -v ': OK$')
```

Ожидается: 662 теста, без `pyusb` не проходят только 11 из `test_fw_io`;
проверка сумм ничего не печатает. Если на Mac упадёт что-то в `test_ctl`,
это находка: записать вывод целиком.

## 2. Установка на колонку

Команды запускать из корня репозитория, IP взять у владельца.

1. Сделать копию и записать память до обновления:

   ```sh
   SPK=capsula@IP_КОЛОНКИ
   ssh -p 2222 $SPK 'tar cf - -C /home/microp micro_agent' > ~/capsula-ctl.tar
   ssh -p 2222 $SPK 'cat /home/a_settings.ini' > ~/capsula-ctl.ini
   tar tf ~/capsula-ctl.tar | grep -c .
   ssh -p 2222 $SPK 'grep MemAvailable /proc/meminfo'
   ```

   Идти дальше, только если в копии больше 10 файлов.

2. Поставить пакеты и перезапустить помощника:

   ```sh
   COPYFILE_DISABLE=1 tar cf - --format=ustar --exclude=__pycache__ \
     -C core/bins/micro_p_libs micro_agent micro_ctl |
     ssh -p 2222 $SPK '/etc/init.d/S99micro_agent.sh stop; sleep 2; tar xf - -C /home/microp && /etc/init.d/S99micro_agent.sh start'
   ```

3. Через 15 секунд проверить помощника и сервер:

   ```sh
   ssh -p 2222 $SPK 'grep __version__ /home/microp/micro_agent/__init__.py /home/microp/micro_ctl/__init__.py; cd /home/microp/logs; grep -E "READY|ERROR" $(ls -t *-agent.log | head -n 1); for P in $(pgrep -f "[m]icro_ctl/server.py"); do grep -E "Pid:|VmRSS" /proc/$P/status; done; grep MemAvailable /proc/meminfo'
   curl -fsS http://IP_КОЛОНКИ:8090/
   curl -s -o /dev/null -w '%{http_code}\n' http://IP_КОЛОНКИ:8090/server.py
   ```

   Ожидается: `micro_agent` 0.1.69, `micro_ctl` 0.1.0, `READY` без
   `ERROR`, ровно один процесс сервера, подсказка по установке и `404`.
   Записать `VmRSS` сервера.

## 3. Команда на компьютере

```sh
curl -fsSL http://IP_КОЛОНКИ:8090/install.sh | bash
```

Владелец вводит пароль: `~/.local/bin/capsulactl login`. Потом:

```sh
PATH="$HOME/.local/bin:$PATH"
capsulactl status
capsulactl logs agent
capsulactl restart agent
sleep 15
capsulactl status
```

Ожидается: `agent`, `ui`, `player` и сервер установки работают до и после
перезапуска; пароль больше не спрашивается.

Отдельно `capsulactl logs agent -f` в терминале: во время слежения
выполнить из другого окна `capsulactl restart agent`. Должны появиться
строки нового запуска. `Ctrl+C` должен остановить команду.

## 4. Микрофон по Wi-Fi

1. Записать нагрузку колонки без микрофона:

   ```sh
   capsulactl shell 'top -b -n 1 | head -n 15; grep MemAvailable /proc/meminfo'
   ```

2. Включить микрофон и записать 10 секунд. Владелец в это время говорит:

   ```sh
   capsulactl --wifi mic > /tmp/capsulactl.log 2>&1 &
   MIC=$!
   sleep 6
   sox -t coreaudio "BlackHole 2ch" -r 16000 -c 1 ~/capsula-check.wav trim 0 10
   sox ~/capsula-check.wav -n stat 2>&1 | grep -E 'Length|Maximum|RMS.*amplitude'
   cat /tmp/capsulactl.log
   capsulactl shell 'top -b -n 1 | head -n 15; grep MemAvailable /proc/meminfo'
   ```

   Ожидается: длина 10 с, `RMS amplitude` заметно больше нуля. Одни нули -
   проверить, дано ли терминалу право на микрофон. Владелец слушает
   `afplay ~/capsula-check.wav`: нет ли треска, пропусков, искажённой
   скорости.

3. Не выключая микрофон, владелец выбирает `BlackHole 2ch` в Zoom или
   QuickTime и оценивает голос и задержку.

4. Остановить и проверить, что на колонке ничего не осталось:

   ```sh
   kill $MIC; sleep 3
   capsulactl shell 'pgrep -f "[c]lient-name=capsulactl" || echo чисто'
   ```

   Ожидается `чисто`.

## 5. Помощник и сбои, пока микрофон включён

Микрофон запускать в отдельном окне терминала: `capsulactl --wifi mic`.

| № | Действие | Ожидается |
|---|---|---|
| 1 | «Морти, который час», 5 раз | отвечает как обычно; выписать `TURN` из журнала |
| 2 | включить радио, «Морти, стоп», 3 раза | слышит имя поверх радио |
| 3 | запустить `capsulactl --wifi mic` ещё раз в другом окне | отказ «микрофон уже включён», первый работает |
| 4 | выключить Wi-Fi на Mac на 15 секунд и включить | «Связь прервалась…», потом звук возвращается сам, задержка не выросла |
| 5 | оставить включённым на 30 минут | звук есть, задержка не выросла |
| 6 | `Ctrl+C`, затем запустить снова и закрыть окно | оба раза команда из раздела 4, пункт 4 печатает `чисто` |

## 6. USB

В прошлый раз колонка была готова, но Mac её не видел (`not attached`).
Владелец берёт кабель, которым прошивал колонку, подключает её прямо к Mac
и разрешает аксессуар, если macOS спросит. Нужен `adb`:
`brew install --cask android-platform-tools`.

```sh
adb devices -l | grep -c ' usb:'
capsulactl --usb status
```

Если устройство видно, повторить раздел 4, пункт 2 с `--usb` вместо
`--wifi`. Затем при работающем `capsulactl mic` выдернуть кабель: связь
должна перейти на Wi-Fi. Если колонка питается от этого кабеля, она
перезагрузится - дождаться загрузки.

Если устройства не видно, записать это и идти дальше: Wi-Fi от USB не зависит.

## 7. После перезагрузки колонки

Владелец перезагружает колонку. Когда «Морти» снова отвечает:

```sh
capsulactl status
curl -fsS http://IP_КОЛОНКИ:8090/ | head -n 1
```

Сервер установки должен подняться сам.

## Откат

Если помощник не доходит до `READY`, свободной памяти меньше 40000 kB или
«Морти» стал хуже слышать и без включённого микрофона:

```sh
ssh -p 2222 $SPK '/etc/init.d/S99micro_agent.sh stop; sh /home/microp/micro_ctl/ctl.sh server stop; tar xf - -C /home/microp; /etc/init.d/S99micro_agent.sh start' < ~/capsula-ctl.tar
```

Прежний помощник папку `micro_ctl` не использует, удалять её не нужно.

## Отчёт

В `research/capsulactl-report.md`:

1. Версия macOS, коммит, результат разделов 1-3.
2. Таблица: память и нагрузка колонки без микрофона и с ним, `VmRSS`
   сервера.
3. Микрофон: `RMS`, оценка голоса и задержки владельцем.
4. Раздел 5 по пунктам: сколько раз из скольких, `TURN` с микрофоном.
5. USB: увидел ли Mac колонку, заработал ли звук.
6. Что не проверено и точный текст всех ошибок.

Записать, что оставлено на колонке: новая версия или откат. Запись
`~/capsula-check.wav` не коммитить. Отчёт закоммитить и запушить в
`usb-mic`.
