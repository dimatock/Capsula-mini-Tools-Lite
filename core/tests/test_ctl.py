"""micro_ctl: сервер установки, capsulactl и команды на колонке."""

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBS = ROOT / "bins" / "micro_p_libs"
sys.path.insert(0, str(LIBS))

from micro_agent import agent  # noqa: E402
from micro_agent.settings import Settings  # noqa: E402
from micro_ctl import server  # noqa: E402

CTL = LIBS / "micro_ctl"
WEB = str(CTL / "web")
BASH = shutil.which("bash")


def request(path, host="192.0.2.5:8090", method="GET"):
    return "{} {} HTTP/1.1\r\nHost: {}\r\n\r\n".format(method, path, host)


class ServerTest(unittest.TestCase):
    def test_install_script_knows_speaker_address(self):
        status, text = server.respond(request("/install.sh"), WEB)
        self.assertEqual(status, "200 OK")
        self.assertIn("http://192.0.2.5:8090/capsulactl", text)
        self.assertNotIn("@HOST@", text)
        self.assertNotIn("@PORT@", text)

    def test_client_is_served_unchanged(self):
        _status, text = server.respond(request("/capsulactl"), WEB)
        self.assertEqual(text, (CTL / "web" / "capsulactl").read_text("utf-8"))

    def test_only_listed_files_are_served(self):
        for path in ("/server.py", "/../server.py", "/web/capsulactl",
                     "//etc/passwd", "/%2e%2e/server.py"):
            self.assertEqual(server.respond(request(path), WEB)[0],
                             "404 Not Found", path)

    def test_host_cannot_inject_shell(self):
        for host in ("a;rm -rf", "$(id)", "`id`", 'a"b', "-o", "", "a b"):
            self.assertEqual(
                server.respond(request("/install.sh", host), WEB)[0],
                "400 Bad Request", host)
        self.assertEqual(server.respond("GET / HTTP/1.1\r\n\r\n", WEB)[0],
                         "400 Bad Request")

    def test_other_methods_are_refused(self):
        for line in (request("/", method="POST"), "", "GET /\r\n"):
            self.assertEqual(server.respond(line, WEB)[0],
                             "405 Method Not Allowed")

    def test_answer_over_socket(self):
        listener = server.listen("127.0.0.1", 0)
        self.addCleanup(listener.close)

        def serve():
            connection, _address = listener.accept()
            server.handle(connection, WEB)
            connection.close()

        thread = threading.Thread(target=serve)
        thread.start()
        client = socket.create_connection(listener.getsockname(), 5)
        client.sendall(request("/capsulactl").encode())
        data = b""
        while True:
            piece = client.recv(4096)
            if not piece:
                break
            data += piece
        client.close()
        thread.join()
        head, body = data.split(b"\r\n\r\n", 1)
        self.assertIn(b"200 OK", head)
        self.assertIn("Content-Length: {}".format(len(body)).encode(), head)
        self.assertEqual(body, (CTL / "web" / "capsulactl").read_bytes())


class AgentTest(unittest.TestCase):
    def commands(self, text=""):
        calls = []
        agent.start_ctl(Settings.from_text(text), calls.append)
        return calls

    def test_agent_starts_server(self):
        self.assertIn("ctl.sh server start ", self.commands()[0])

    def test_setting_stops_server(self):
        self.assertIn("ctl.sh server stop ",
                      self.commands("[ctl]\nenabled=false\n")[0])


@unittest.skipUnless(BASH and os.name == "posix", "нужен bash")
class ScriptTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.bin = self.home / "stubs"
        self.bin.mkdir()
        self.client = self.home / ".local" / "bin" / "capsulactl"
        self.env = {"HOME": str(self.home), "SHELL": "/bin/zsh",
                    "PATH": "{}:/usr/bin:/bin".format(self.bin)}

    def stub(self, name, text):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + text, encoding="utf-8")
        path.chmod(0o755)

    def run_(self, *args, **extra):
        return subprocess.run(
            [str(arg) for arg in args], env=dict(self.env, **extra),
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", timeout=30)

    def install(self):
        self.stub("curl", 'cp "{}/capsulactl" "$4"\n'.format(WEB))
        script = server.respond(request("/install.sh"), WEB)[1]
        return subprocess.run(
            [BASH], input=script, env=self.env, capture_output=True,
            text=True, encoding="utf-8", timeout=30)

    def test_scripts_parse(self):
        for path in (CTL / "ctl.sh", CTL / "web" / "install.sh",
                     CTL / "web" / "capsulactl"):
            result = self.run_(BASH, "-n", path)
            self.assertEqual(result.stderr, "", path)

    def test_install_saves_address(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(".zshrc", result.stdout)
        self.assertTrue(os.access(self.client, os.X_OK))
        self.assertEqual(self.run_(self.client, "host").stdout,
                         "192.0.2.5\n")
        self.assertEqual([path.name for path in
                          self.client.parent.iterdir()], ["capsulactl"])

    def test_failed_download_keeps_installed_client(self):
        self.install()
        before = self.client.read_bytes()
        self.stub("curl", 'echo "if broken" > "$4"\n')
        script = server.respond(request("/install.sh"), WEB)[1]
        result = subprocess.run([BASH], input=script, env=self.env,
                                capture_output=True, text=True,
                                encoding="utf-8", timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.client.read_bytes(), before)

    def test_bad_arguments_do_not_reach_speaker(self):
        self.install()
        self.stub("ssh", 'echo called >>"$HOME/ssh.log"\n')
        for args in (("host", "-oProxyCommand=id"), ("host", "a;b"),
                     ("logs", "../x"), ("restart", "$(id)"), ("unknown",)):
            self.assertNotEqual(self.run_(self.client, *args).returncode, 0,
                                args)
        self.assertFalse((self.home / "ssh.log").exists())
        self.assertEqual(self.run_(self.client, "host").stdout,
                         "192.0.2.5\n")

    def test_password_goes_through_askpass_only(self):
        self.install()
        config = self.home / ".config" / "capsulactl"
        (config / "password").write_text("se cret\n", encoding="utf-8")
        self.stub("ssh", 'echo "$@"; echo "askpass=$($SSH_ASKPASS)"\n')
        result = self.run_(self.client, "--wifi", "status")
        self.assertIn("askpass=se cret", result.stdout)
        self.assertEqual(result.stdout.count("se cret"), 1)
        self.assertIn("capsula@192.0.2.5 sh /home/microp/micro_ctl/ctl.sh "
                      "status", result.stdout)

    def test_usb_picks_speaker_not_phone(self):
        self.install()
        self.stub("adb", """
if [ "$1" = devices ]; then
    echo "PHONE  device usb:1-1 model:x"
    echo "SPEAKER  device usb:1-2 model:y"
    echo "192.0.2.9:5555 device model:z"
    exit
fi
[ "$2" = SPEAKER ] || exit 1
case "$*" in
    *"echo capsula"*) printf 'capsula\\r\\n' ;;
    *) echo "$*" ;;
esac
""")
        self.assertEqual(
            self.run_(self.client, "status").stdout,
            "-s SPEAKER shell sh /home/microp/micro_ctl/ctl.sh status\n")

    def test_log_following_keeps_ctrl_c(self):
        # С -n ssh переводит терминал в режим, где Ctrl+C не работает.
        self.install()
        config = self.home / ".config" / "capsulactl"
        (config / "password").write_text("x\n", encoding="utf-8")
        self.stub("ssh", 'echo "$@"\n')
        words = self.run_(self.client, "--wifi", "logs", "ui",
                          "-f").stdout.split()
        self.assertIn("-tt", words)
        self.assertNotIn("-n", words)

    def test_old_ssh_is_refused_before_password(self):
        self.install()
        config = self.home / ".config" / "capsulactl"
        (config / "password").write_text("x\n", encoding="utf-8")
        for version, refused in (("OpenSSH_8.1p1, LibreSSL", True),
                                 ("OpenSSH_7.9p1 Debian", True),
                                 ("OpenSSH_8.4p1", False),
                                 ("OpenSSH_10.0p2 Debian", False)):
            self.stub("ssh", 'echo "{}"\n'.format(version))
            result = self.run_(self.client, "--wifi", "status")
            self.assertEqual("8.4" in result.stderr, refused, version)

    def microphone(self, **stubs):
        """Запустить `capsulactl mic` с заглушками Linux."""
        self.install()
        config = self.home / ".config" / "capsulactl"
        (config / "password").write_text("x\n", encoding="utf-8")
        self.stub("uname", "echo Linux\n")
        self.stub("pactl", """
case "$1" in
    load-module) echo 7 ;;
    unload-module) echo "$2" >>"$HOME/unloaded" ;;
esac
""")
        self.stub("pacat", 'echo >"$HOME/playing"; exec cat >/dev/null\n')
        self.stub("ssh", stubs.get("ssh", """
case "$*" in
    -V) echo OpenSSH_9.6p1 ;;
    *mic-check*) echo ok ;;
    *) while :; do echo sound; sleep 0.1; done ;;
esac
"""))
        process = subprocess.Popen(
            [str(self.client), "--wifi", "mic"], env=self.env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            start_new_session=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def wait_for(self, name):
        for _attempt in range(100):
            if (self.home / name).exists():
                return
            time.sleep(0.05)
        self.fail("нет " + name)

    def test_closing_window_stops_microphone(self):
        process = self.microphone()
        self.wait_for("playing")
        process.send_signal(signal.SIGHUP)  # только самому скрипту
        self.assertEqual(process.wait(5), 0)
        self.assertEqual((self.home / "unloaded").read_text(), "7\n7\n")
        self.assertFalse(
            (self.home / ".config/capsulactl/mic.lock").exists())

    def test_second_microphone_does_not_break_first(self):
        process = self.microphone()
        self.wait_for("playing")
        second = self.run_(self.client, "--wifi", "mic")
        self.assertEqual(second.returncode, 1)
        self.assertIn("уже включён", second.stderr)
        self.assertIsNone(process.poll())
        self.assertFalse((self.home / "unloaded").exists())
        process.terminate()
        process.wait(5)

    def test_wrong_password_after_break_is_reported(self):
        process = self.microphone(ssh="""
case "$*" in
    *mic-check*)
        [ -f "$HOME/playing" ] || { echo ok; exit; }
        echo "Permission denied (password)."; exit 255 ;;
    *) echo sound; sleep 0.5 ;;
esac
""")
        output, _errors = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 1)
        self.assertIn("capsulactl login", output)

    def speaker(self, *args):
        """Запустить ctl.sh только с командами, которые есть на колонке."""
        tools = self.home / "speaker"
        if not tools.exists():
            tools.mkdir()
            for name in ("cat", "cut", "grep", "head", "ls", "pgrep", "rm",
                         "sh", "sleep", "tail", "uptime"):
                (tools / name).symlink_to(shutil.which(name))
        return subprocess.Popen(
            ["sh", str(CTL / "ctl.sh")] + list(args),
            env={"PATH": "{}:{}".format(self.bin, tools),
                 "HOME": str(self.home), "CAPSULA_ROOT": str(self.home),
                 "CAPSULA_INIT": str(self.home / "init"),
                 "CAPSULA_TMP": str(self.home)},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            start_new_session=True)

    def test_server_outlives_session(self):
        self.stub("micropython", 'echo >"$HOME/serving"\n'
                                 'while :; do sleep 0.1; done\n')
        process = self.speaker("server", "start")
        self.addCleanup(lambda: self.speaker("server", "stop").communicate())
        self.assertEqual(process.communicate(timeout=10)[0], "")
        self.wait_for("serving")
        for number in (signal.SIGHUP, signal.SIGINT):
            os.killpg(process.pid, number)
        time.sleep(0.3)
        self.assertIn("сервер установки: работает",
                      self.speaker("status").communicate(timeout=10)[0])
        self.speaker("server", "stop").communicate(timeout=10)
        self.assertIn("сервер установки: не работает",
                      self.speaker("status").communicate(timeout=10)[0])

    def test_status_shows_why_server_failed(self):
        self.stub("micropython", 'echo "OSError: 98" >&2; exit 1\n')
        self.speaker("server", "start").communicate(timeout=10)
        time.sleep(0.3)
        self.assertIn("сервер установки: не работает\nOSError: 98\n",
                      self.speaker("status").communicate(timeout=10)[0])

    def test_restart_survives_lost_connection(self):
        init = self.home / "init"
        init.mkdir()
        (init / "S99micro_agent.sh").write_text(
            'echo stop; sleep 1; echo start; echo >"$HOME/started"\n'
            'trap "echo >\\"$HOME/terminated\\"; exit" TERM\n'
            'while :; do sleep 0.1; done\n', encoding="utf-8")
        process = self.speaker("restart", "agent")
        process.stdout.readline()
        process.stdout.close()
        time.sleep(0.2)
        os.killpg(process.pid, signal.SIGHUP)
        self.wait_for("started")
        time.sleep(0.2)
        # Остановка службы через TERM должна работать и после этого.
        os.killpg(process.pid, signal.SIGTERM)
        self.wait_for("terminated")
        process.wait(5)

    def test_log_follows_new_file(self):
        logs = self.home / "logs"
        logs.mkdir()
        (logs / "1-agent.log").write_text("old\n", encoding="utf-8")
        os.utime(logs / "1-agent.log", (1, 1))
        process = subprocess.Popen(
            ["sh", str(CTL / "ctl.sh"), "logs", "agent", "-f"],
            env=dict(self.env, CAPSULA_ROOT=str(self.home)),
            stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(process.stdout.close)
        self.assertEqual(process.stdout.readline(), "old\n")
        (logs / "2-agent.log").write_text("new\n", encoding="utf-8")
        self.assertEqual(process.stdout.readline(), "new\n")
        os.killpg(process.pid, signal.SIGTERM)
        self.assertEqual(process.wait(5), 0)

    def test_speaker_reports_missing_microphone(self):
        self.stub("pactl", "echo '1 mics module'\n")
        self.assertEqual(
            self.run_("sh", CTL / "ctl.sh", "mic-check",
                      PULSE_SERVER="unix:/x").stdout, "нет микрофона speex\n")
        self.stub("pactl", "echo '0 speex module'\n")
        self.assertEqual(
            self.run_("sh", CTL / "ctl.sh", "mic-check",
                      PULSE_SERVER="unix:/x").stdout, "ok\n")

    def test_speaker_shows_latest_log(self):
        logs = self.home / "logs"
        logs.mkdir()
        for index, name in enumerate(("1-agent.log", "2-agent.log",
                                      "3-ui.log")):
            (logs / name).write_text(name, encoding="utf-8")
            os.utime(logs / name, (index, index))
        result = self.run_("sh", CTL / "ctl.sh", "logs", "agent",
                           CAPSULA_ROOT=str(self.home))
        self.assertEqual(result.stdout, "2-agent.log")


if __name__ == "__main__":
    unittest.main()
