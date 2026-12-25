"""Перевірки вибору порогу: python engine/test_tune.py"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tune, voice

at = lambda *levels, age=.5: [(d, age) for d in levels]
HUMAN = [-22, -20, -21, -17, -18]


class Choose(unittest.TestCase):
    def test_usual(self): self.assertEqual(tune.choose(at(-39, -45, -50), HUMAN)[:2], (-34.0, 2.0))
    def test_no_echo(self): self.assertEqual(tune.choose([], HUMAN)[0], -35)
    def test_loud_echo(self): self.assertEqual(tune.choose(at(-31, -33, -36), HUMAN)[0], -26)
    def test_quiet_person(self):
        gate = tune.choose(at(-50, -52), [-36, -35, -37, -34, -36])[0]; self.assertTrue(-50 < gate <= -42, gate)
    def test_close_levels(self): self.assertTrue(-30 < tune.choose(at(-30, -31, -32), HUMAN)[0] < -21)
    def test_no_gap(self): self.assertIsNone(tune.choose(at(-24, -25), HUMAN)[0])
    def test_silent_person(self): self.assertIsNone(tune.choose(at(-40), [-20, -21])[0])
    def test_stray_noise(self): self.assertEqual(tune.choose(at(-15, -40, -41, -45), HUMAN)[0], -35)
    def test_long_echo(self):
        self.assertEqual(tune.choose(at(-45, age=2.6), HUMAN)[1], 3.1); self.assertEqual(tune.choose(at(-45, age=6), HUMAN)[1], 4)
    def test_human_level(self):
        c = lambda *x: [dict(db=d, p=p) for d, p in x]
        self.assertEqual(tune.human_level(c((-40, .9), (-27, .9), (-20, .9), (-15, .9)), -40), -20)
        self.assertIsNone(tune.human_level(c((-40, .9), (-15, .1)), -40))


class Measure(unittest.TestCase):
    def run_with(self, silent, again):
        t = tune.Tuner.__new__(tune.Tuner); t.log = []; t.say = lambda *a: t.log.append(' '.join(a)); t.open = lambda: None
        t.child = type('C', (), {'close': lambda s: None})(); left = [*silent, *again]; sleep, tune.time.sleep = tune.time.sleep, lambda s: None

        def play(text, person=False):
            if text != tune.PHRASE: return []
            return [dict(db=d, p=.9, age=1) for d in ([-20] if person else left.pop(0))]
        t.play = play
        try: return t.measure(), left, t
        finally: tune.time.sleep = sleep

    TALK = [-35, -33, -30, -34]

    def test_talk_nearby(self):  # справжній випадок: один прогін із шести
        (echo, human), left, t = self.run_with([[], [], [], [], [], self.TALK], [[], [], []])
        self.assertEqual((echo, left), ([], [])); self.assertEqual(tune.choose(echo, human)[0], -35)

    def test_real_echo_comes_back(self):
        (echo, _), left, _ = self.run_with([[], [], self.TALK, [], [], []], [[], [-31], []]); self.assertEqual((len(echo), left), (5, []))

    def test_steady_echo_not_repeated(self):
        (echo, _), left, _ = self.run_with([[-33], [-35], [-34], [-33], [-36], [-34]], []); self.assertEqual((len(echo), left), (6, []))

    def test_quiet_start_echo_kept(self):
        (echo, _), left, _ = self.run_with([[-39], [], [], [], [], []], []); self.assertEqual((len(echo), left), (1, []))


class Saved(unittest.TestCase):
    def test_file(self):
        with tempfile.TemporaryDirectory() as d:
            here, voice.HERE = voice.HERE, os.path.join(d, 'engine'); os.mkdir(voice.HERE)
            try:
                self.assertEqual(voice.tuned(), [])
                for text, args in (('{"gate":-31.5,"settle":2.5}', ['--gate', '-31.5', '--settle', '2.5']), ('{"gate":5,"settle":2}', []), ('{"gate":"x"}', []), ('[]', []), ('', [])):
                    with open(os.path.join(d, 'tuning.json'), 'w') as f: f.write(text)
                    self.assertEqual(voice.tuned(), args, text)
            finally: voice.HERE = here


if __name__ == '__main__': unittest.main()
