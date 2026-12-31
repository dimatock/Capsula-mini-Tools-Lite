"""Сервисы колонки включают сборку мусора до начала работы."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bins" / "micro_p_libs"))

import micro_agent.agent
import micro_agent.log
import micro_agent.settings
import micro_player.log
import micro_player.service
import micro_ui.log
import micro_ui.main


class Stop(Exception):
    pass


class GcThresholdTest(unittest.TestCase):
    def check(self, module, target, name):
        gc = mock.Mock(spec=["threshold"])

        def first_step(*args, **kwargs):
            gc.threshold.assert_called_once_with(module.GC_THRESHOLD)
            raise Stop

        with mock.patch.object(module, "gc", gc), \
                mock.patch.object(target, name, first_step), \
                self.assertRaises(Stop):
            module.main()

    def test_services(self):
        self.check(micro_agent.agent, micro_agent.settings.Settings, "load")
        self.check(micro_player.service, micro_player.service,
                   "PlayerService")
        self.check(micro_ui.main, micro_ui.main, "Spectrum")

    def test_log_writers(self):
        for module in (micro_agent.log, micro_player.log, micro_ui.log):
            with self.subTest(module=module.__name__):
                self.check(module, module, "LogWriter")


if __name__ == "__main__":
    unittest.main()
