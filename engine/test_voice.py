"""Перевірки рішень розмови без мікрофона й моделей: python engine/test_voice.py"""
import os, queue, sys, threading, time, types, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voice

REPLY = 'Дивись, тут є кілька варіантів. Найпростіше поставити датчик руху біля дверей. Другий варіант складніший.'


class Decide(unittest.TestCase):
    def setUp(self):
        self.out = []; self.io = []; voice.emit = lambda **o: self.out.append(o)
        c = self.c = voice.Conversation.__new__(voice.Conversation)
        c.guard = threading.RLock(); c.chunks = {}; c.sent = []; c.done = set(); c.u = c.state = c.skip = None
        c.playing = c.cut = c.busy = c.muted = c.quiet = False; c.ended = True; c.spoken = ''; c.quiet_at = -1e9
        c.sp = types.SimpleNamespace(gen=0, q=queue.Queue()); c.split = c._splitter(); c.turn = lambda a: .9
        c.io_send = lambda **o: self.io.append(o); self.n = 0

    def reply(self, done=1):
        self.c.handle('mod', {'op': 'start'}); self.c.handle('mod', {'op': 'say', 'text': REPLY}); self.c.handle('mod', {'op': 'done'})
        self.c.done = set(range(done)); self.assertTrue(self.c.playing)

    def finish_reply(self): self.c.done = set(range(len(self.c.sent))); self.c.check(); self.assertFalse(self.c.playing)

    def say(self, text, voiced=6):
        self.out.clear(); self.io.clear(); self.n += 1; u = self.n
        for e in (dict(ev='voice', n=1), dict(ev='voice', n=2), dict(ev='pause', voiced=voiced, pcm=''),
                  dict(ev='text', len=1, text=text), dict(ev='silence', ms=2400)): self.c.hear({**e, 'u': u})
        return next((o['ev'] for o in self.out if o['ev'] in ('ignored', 'prompt', 'abort', 'repeat', 'quit')), None)

    def test_garbage_during_reply(self):
        for t in ("Ye'.", '34.', '100%.', "'4", "'", '.', 'Look.'):
            with self.subTest(t):
                self.reply(); self.assertEqual(self.say(t), 'ignored'); self.assertTrue(self.c.playing)
                self.assertEqual([o['op'] for o in self.io][-3:], ['finish', 'duck', 'resume'])

    def test_own_words(self):
        self.reply(); self.assertEqual(self.say('поставити датчик руху біля'), 'ignored')
        self.assertEqual(self.say('Другий варіант складніший'), 'prompt')  # ще не прозвучало, тож це людина

    def test_speech_during_reply(self):
        for t, ev in (('Стоп.', 'abort'), ('stop', 'abort'), ('Топа.', 'abort'), ('Повтори, будь ласка.', 'repeat'), ('Заверши розмову.', 'quit'),
                      ('Поки ні.', 'prompt'), ('А якщо датчик зламається?', 'prompt'), ('Зачекай, а що з другим варіантом?', 'prompt')):
            with self.subTest(t): self.c.cut = False; self.reply(); self.assertEqual(self.say(t), ev)

    def test_after_reply(self):
        self.reply(); self.finish_reply(); self.assertEqual(self.say('34.'), 'ignored')
        self.c.quiet_at = time.monotonic() - 3; self.assertEqual(self.say('34.'), 'prompt')

    def test_silence(self):
        for t in ('3', 'Так.', 'OK.', 'Docker.', 'USB', 'Ok', 'stop'):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'prompt')
        for t in ("Ye'.", "'", '.', ''):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'ignored')

    def test_number_said_before_reply(self):
        self.c.hear(dict(ev='voice', n=1, u=1)); self.reply(); self.out.clear()
        for e in (dict(ev='pause', voiced=2, pcm=''), dict(ev='text', len=1, text='3'), dict(ev='silence', ms=2400)): self.c.hear({**e, 'u': 1})
        self.assertIn('prompt', [o['ev'] for o in self.out])

    def test_mute_mid_speech(self):
        self.c.hear(dict(ev='voice', n=1, u=1)); self.c.handle('mod', {'op': 'mute', 'on': True}); self.c.handle('mod', {'op': 'mute', 'on': False})
        self.assertIn(dict(op='finish', u=1), self.io); self.out.clear()
        for e in (dict(ev='voice', n=2), dict(ev='pause', voiced=2, pcm=''), dict(ev='text', len=1, text='старе'), dict(ev='silence', ms=2400)): self.c.hear({**e, 'u': 1})
        self.assertNotIn('prompt', [o['ev'] for o in self.out]); self.n = 1; self.assertEqual(self.say('Нова репліка.'), 'prompt')


if __name__ == '__main__': unittest.main()
