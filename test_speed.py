import os
import unittest
from unittest.mock import patch
import bot
import isolated
from test_bot import document, noop


class Speed(unittest.TestCase):
    def test_estimate_restarts(self):
        p = bot.Progress(1, 2)
        with patch.object(p, 'edit') as edit:
            for n in (0, 7, 9, 11, 15):
                p.last = -10
                p.page(n, 330, {"start": 7 if n else 0})
                self.assertEqual("Осталось" in edit.call_args.args[0], n == 15)

    def test_fallback_order(self):
        monitor = isolated.monitor
        data = document(12)
        for fallback in ('safe', 'poppler'):
            def force(args, *rest):
                stage = rest[-1]
                if stage == 'read' or (fallback == 'poppler' and stage in ('safe','serial')):
                    return -11
                return monitor(args, *rest)

            def tick(n, total, info):
                steps.add(info.get("step"))

            outputs = []
            for workers in ('1', '2'):
                steps = set()
                with patch.dict(os.environ, PDFSCAN_WORKERS=workers), patch.object(isolated, "monitor", force):
                    outputs.append(isolated.convert(None, data, bot.DEFAULT, tick, noop, noop))
                if workers == '2':
                    self.assertIn('Резерв · 2 процесса', steps)
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual([i for i, _ in outputs[1][0]], list(range(12)))
