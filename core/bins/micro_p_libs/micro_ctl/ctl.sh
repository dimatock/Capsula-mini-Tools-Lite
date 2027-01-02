#!/bin/sh
# Команды capsulactl на колонке. Вызывает их capsulactl с компьютера
# по SSH или ADB. В BusyBox колонки нет sed, awk, timeout и setsid.
ROOT=${CAPSULA_ROOT:-/home/microp}
INIT=${CAPSULA_INIT:-/etc/init.d}
TMP=${CAPSULA_TMP:-/tmp}
SERVER=$ROOT/micro_ctl/server.py
SERVER_ERRORS=$TMP/micro_ctl.err
# speex - один канал, из которого вычтен звук самой колонки.
SOURCE=speex

pulse() {
    [ -n "$PULSE_SERVER" ] && return 0
    for SOCKET in $(ls -t /tmp/pulse-*/native /run/user/*/pulse/native \
            2>/dev/null); do
        if [ -S "$SOCKET" ]; then
            export PULSE_SERVER="unix:$SOCKET"
            return 0
        fi
    done
    return 1
}

# Отдельно от mic: по ADB ошибки попали бы прямо в звук.
mic_check() {
    if ! pulse; then
        echo "не найден PulseAudio"
    elif ! pactl list short sources 2>/dev/null | grep -qw "$SOURCE"; then
        echo "нет микрофона $SOURCE"
    else
        echo ok
    fi
}

mic() {
    pulse || exit 1
    exec parec --device="$SOURCE" --rate=16000 --channels=1 \
        --format=s16le --raw --latency-msec=40 \
        --client-name=capsulactl 2>/dev/null
}

init_script() {
    case "$1" in
        agent) echo "$INIT/S99micro_agent.sh" ;;
        ui) echo "$INIT/S98micro_ui.sh" ;;
        player) echo "$INIT/S97micro_player.sh" ;;
        *) return 1 ;;
    esac
}

server_pids() {
    pgrep -f "$SERVER" 2>/dev/null
}

server_stop() {
    for PID in $(server_pids); do
        kill "$PID" 2>/dev/null
    done
    i=0
    while [ "$i" -lt 10 ] && [ -n "$(server_pids)" ]; do
        sleep 0.1
        i=$((i + 1))
    done
}

server_start() {
    server_stop
    export MICROPYPATH="$ROOT:/usr/lib/micropython:.frozen"
    # Сервер должен пережить конец сеанса. При нехватке памяти помощник
    # важнее него.
    (trap '' HUP INT
     echo 500 2>/dev/null >/proc/self/oom_score_adj
     exec micropython -X heapsize=512K "$SERVER") \
        </dev/null >/dev/null 2>"$SERVER_ERRORS" &
}

status() {
    echo "Работает: $(uptime | cut -d, -f1)"
    grep -E '^Mem(Total|Available):' /proc/meminfo
    for NAME in agent ui player; do
        if sh "$(init_script "$NAME")" status >/dev/null 2>&1; then
            echo "$NAME: работает"
        else
            echo "$NAME: не работает"
        fi
    done
    if [ -n "$(server_pids)" ]; then
        echo "сервер установки: работает"
    else
        echo "сервер установки: не работает"
        tail -n 1 "$SERVER_ERRORS" 2>/dev/null
    fi
    for FILE in "$ROOT"/micro_*/__init__.py; do
        VERSION=$(grep '^__version__' "$FILE" | cut -d'"' -f2)
        [ -n "$VERSION" ] || continue
        NAME=${FILE%/__init__.py}
        echo "${NAME##*/} $VERSION"
    done
}

latest_log() {
    ls -t "$ROOT"/logs/*-"$1".log 2>/dev/null | head -n 1
}

# Служба начинает новый файл при каждом запуске и каждые 128 КБ.
follow() {
    FILE=
    TAIL=
    FROM=50
    trap 'kill $TAIL 2>/dev/null; exit 0' INT TERM HUP
    while true; do
        LATEST=$(latest_log "$1")
        if [ "$LATEST" != "$FILE" ]; then
            if [ -n "$TAIL" ]; then
                # tail проверяет файл раз в секунду: дать дочитать конец.
                sleep 1.5
                kill "$TAIL" 2>/dev/null
            fi
            FILE=$LATEST
            tail -n "$FROM" -f "$FILE" &
            TAIL=$!
            FROM=+1
        fi
        sleep 1
    done
}

logs() {
    init_script "$1" >/dev/null || usage
    LOG=$(latest_log "$1")
    if [ -z "$LOG" ]; then
        echo "журнала $1 нет"
        exit 1
    fi
    if [ "$2" = "-f" ]; then
        follow "$1"
    fi
    exec tail -n 200 "$LOG"
}

restart() {
    if [ "$1" = all ]; then
        for NAME in player ui agent; do
            restart "$NAME"
        done
        return
    fi
    SCRIPT=$(init_script "$1") || usage
    echo "Перезапускаю $1"
    # Обрыв связи не должен застать службу остановленной, поэтому скрипт
    # не реагирует на конец сеанса и пишет в файл. TERM не трогать: им
    # останавливают службу, а игнорирование перешло бы к ней.
    OUT=$TMP/micro_ctl_restart.$$
    (trap '' HUP INT
     exec sh "$SCRIPT" restart) </dev/null >"$OUT" 2>&1
    CODE=$?
    cat "$OUT"
    rm -f "$OUT"
    return "$CODE"
}

usage() {
    echo "Usage: $0 {mic|mic-check|status|logs|restart|server}" >&2
    exit 2
}

case "$1" in
    mic) mic ;;
    mic-check) mic_check ;;
    status) status ;;
    logs) logs "$2" "$3" ;;
    restart) restart "$2" ;;
    server)
        case "$2" in
            start) server_start ;;
            stop) server_stop ;;
            *) usage ;;
        esac
        ;;
    *) usage ;;
esac
