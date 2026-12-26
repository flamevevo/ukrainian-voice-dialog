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
        c.playing = c.cut = c.busy = c.muted = c.quiet = False; c.ended = True; c.spoken = c.kept = ''; c.kept_cut = c.late = c.skip_par = None; c.pars = []; c.named = c.aside = False; c.mine = True; c.awake_until = 0; c.chime = lambda called=False: self.io.append(dict(op='chime')); c.quiet_at = -1e9
        c.sp = types.SimpleNamespace(gen=0, q=queue.Queue(), rate=1.0); c.split = c._splitter(); c.turn = lambda a: .9
        c.io_send = lambda **o: self.io.append(o); self.n = 0

    def reply(self, done=1):
        self.c.handle('mod', {'op': 'start'}); self.c.handle('mod', {'op': 'say', 'text': REPLY}); self.c.handle('mod', {'op': 'done'})
        self.c.done = set(range(done)); self.assertTrue(self.c.playing)

    def finish_reply(self): self.c.done = set(range(len(self.c.sent))); self.c.check(); self.assertFalse(self.c.playing)

    def say(self, text, voiced=6, conf=.9):
        self.out.clear(); self.io.clear(); self.n += 1; u = self.n
        for e in (dict(ev='voice', n=1), dict(ev='voice', n=2), dict(ev='pause', voiced=voiced, pcm=''),
                  dict(ev='text', len=1, text=text, conf=conf), dict(ev='silence', ms=2400)): self.c.hear({**e, 'u': u})
        return next((o['ev'] for o in self.out if o['ev'] in ('ignored', 'prompt', 'abort', 'repeat', 'quit', 'kept', 'muted', 'status', 'named', 'rate', 'skip', 'called')), None)

    def sent(self): return [o for o in self.out if o['ev'] == 'prompt'][-1]['text']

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

    def test_noise_made_into_words(self):
        for t, conf, ev in (('100%.', .3, 'ignored'), ('4.', .39, 'ignored'), ('1', .2, 'ignored'), ('Да,', .1, 'ignored'), ('Продолжение следует...', .94, 'ignored'),
                            ('3.', .52, 'prompt'), ('100%.', .97, 'prompt'), ('Не', .29, 'prompt'), ('Запусти всі тести ще раз.', .3, 'prompt')):
            with self.subTest(t, conf=conf): self.setUp(); self.assertEqual(self.say(t, conf=conf), ev)

    def begin(self, u=1):
        for n in (1, 2, 3): self.c.hear(dict(ev='voice', n=n, u=u))

    def last(self, text, u=1, conf=.9):
        self.out.clear()
        for e in (dict(ev='pause', voiced=5, pcm=''), dict(ev='text', len=9, text=text, conf=conf)): self.c.hear({**e, 'u': u, 'last': True})

    def test_mute_right_after_speech(self):
        self.begin(); self.c.handle('mod', {'op': 'mute', 'on': True}); self.assertIn(dict(op='flush', u=1), self.io); self.assertEqual(self.c.state[0], 'muted')
        self.c.hear(dict(ev='text', len=3, text='Перевір', u=1)); self.assertNotIn('prompt', [o['ev'] for o in self.out])  # проміжний текст не рахується
        self.last('Перевір погоду на завтра.'); self.assertEqual(self.sent(), 'Перевір погоду на завтра.'); self.assertEqual(self.c.state[0], 'muted')
        self.begin(2); self.last('Чуже.', 2); self.assertNotIn('prompt', [o['ev'] for o in self.out])  # після вимкнення не слухаємо
        self.c.handle('mod', {'op': 'mute', 'on': False}); self.n = 2; self.assertEqual(self.say('Нова репліка.'), 'prompt')

    def test_mute_and_unmute_quickly(self):
        self.begin(); self.c.handle('mod', {'op': 'mute', 'on': True}); self.c.handle('mod', {'op': 'mute', 'on': False}); self.begin(2)
        self.last('Перша думка.'); self.assertEqual(self.sent(), 'Перша думка.'); self.assertEqual(self.c.u['id'], 2)

    def test_mute_while_interrupting(self):
        self.reply(); self.begin(); self.c.handle('mod', {'op': 'mute', 'on': True}); self.last('А якщо він зламається?'); self.assertFalse(self.c.playing); self.assertEqual(self.sent(), 'А якщо він зламається?')
        self.setUp(); self.reply(); self.begin(); self.c.handle('mod', {'op': 'mute', 'on': True}); self.last('4.', conf=.2)
        self.assertTrue(self.c.playing); self.assertEqual(self.io[-1]['op'], 'resume')  # шум відповіді не обриває

    def test_wait_keeps_thought(self):
        self.assertEqual(self.say('Додай на панель кнопку, чекай.'), 'kept'); self.assertEqual(self.c.state, ('waiting', 'Додай на панель кнопку'))
        for t in ('Чекай.', 'Чикай.', 'Шикай.', 'Ну чекай.', 'Секунду.', 'Зачекай, я що думаю.'):
            with self.subTest(t): self.assertNotIn(self.say(t), ('prompt', 'abort')); self.assertEqual(self.c.kept, 'Додай на панель кнопку')
        self.assertEqual(self.say('Для світла. Зачекай, я ще думаю.'), 'kept'); self.say('Так.'); self.assertTrue(self.c.kept)
        self.assertEqual(self.say('Синього кольору.'), 'kept'); self.assertEqual(self.sent(), 'Додай на панель кнопку… Для світла. Так. Синього кольору.')
        self.assertEqual(self.c.kept, '')

    def test_wait_is_not_always_command(self):
        for t in ('Поки що не чекай.', 'Я хочу зробити на слово чекай.', 'Зачекай, а що з другим варіантом?', 'Постав таймер на хвилинку.', 'Чекай на відповідь сервера і запиши її.'):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'prompt'); self.assertEqual(self.sent(), t)
        self.setUp(); self.assertEqual(self.say('Чекай.'), 'ignored'); self.assertEqual(self.c.kept, '')

    def test_wait_during_reply(self):
        self.reply(); self.assertEqual(self.say('А якщо датчик, чекай.'), 'kept'); self.assertFalse(self.c.playing); self.assertIn(dict(op='stop'), self.io)
        self.say('Зламається вночі?'); e = [o for o in self.out if o['ev'] == 'prompt'][0]
        self.assertEqual(e['text'], 'А якщо датчик… Зламається вночі?'); self.assertIn('датчик руху', e['cut'])  # Claude знає, на чому його перебили
        self.setUp(); self.reply(); self.assertEqual(self.say('Чекай.'), 'abort')

    def test_wait_while_thinking(self):
        self.c.handle('mod', {'op': 'start'}); self.assertEqual(self.say('І ще одне, чекай.'), 'kept')
        self.c.handle('mod', {'op': 'say', 'text': REPLY}); self.assertFalse(self.c.playing)  # відповідь не заважає думати
        self.setUp(); self.c.handle('mod', {'op': 'start'}); self.assertEqual(self.say('Чекай.'), 'abort')

    def test_stop_drops_kept(self):
        self.say('Видали стару гілку, чекай.'); self.assertEqual(self.say('Стоп.'), 'kept'); self.assertEqual(self.c.kept, '')
        self.assertNotIn('prompt', [o['ev'] for o in self.out]); self.say('Покажи гілки.'); self.assertEqual(self.sent(), 'Покажи гілки.')

    def test_mute_by_voice(self):
        for t in ('Вимкни мікрофон.', 'Вимкну мікрофон.', 'Вимкни микрофон.', 'Вемкну микрофон.', 'Бемкну микрофон.', 'Бемк на микрофон.', 'Дякую, вимкни мікрофон.', 'Вимкни мікрофон, будь ласка.'):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'muted'); self.assertEqual(self.c.state[0], 'muted'); self.assertIsNone(self.say('Це вже не чутно.'))
        self.c.handle('mod', {'op': 'mute', 'on': False}); self.assertEqual(self.say('Мене знову чути.'), 'prompt')

    def test_mute_during_reply(self):
        self.reply(); self.assertEqual(self.say('Вимкни мікрофон.'), 'muted'); self.assertTrue(self.c.playing)  # відповідь дограє до кінця
        self.assertNotIn(dict(op='stop'), self.io); self.assertEqual([o['op'] for o in self.io][-2:], ['duck', 'resume'])

    def test_request_then_mute(self):
        self.say('Перевір усе і вимкни мікрофон.'); self.assertEqual([o['ev'] for o in self.out if o['ev'] in ('prompt', 'quit', 'muted')], ['prompt', 'muted'])
        self.assertEqual(self.sent(), 'Перевір усе'); self.assertFalse([o for o in self.out if o['ev'] == 'prompt'][0]['last'])
        self.c.handle('mod', {'op': 'start'}); self.assertEqual(self.c.state[0], 'muted')
        self.c.handle('mod', {'op': 'say', 'text': REPLY}); self.assertTrue(self.c.playing)  # відповідь звучить і з вимкненим мікрофоном

    def test_quit(self):
        for t in ('Заверши розмову.', 'Дякую, на сьогодні все, заверши розмову.', 'Вимкни мікрофон і заверши розмову.', 'Заверши розмову і вимкни мікрофон, будь ласка.', 'Можеш завершити розмову.', 'Кінець розмови.'):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'quit')
        self.setUp(); self.say('Запусти тести й виклади звіт. Заверши розмову.'); self.assertEqual([o['ev'] for o in self.out if o['ev'] in ('prompt', 'quit')], ['prompt', 'quit'])
        self.assertEqual(self.sent(), 'Запусти тести й виклади звіт.'); self.assertTrue([o for o in self.out if o['ev'] == 'prompt'][0]['last'])

    def test_not_a_command(self):
        for t in ('Не вимикай мікрофон.', 'Ввімкни мікрофон.', 'Увімкни мікрофон.', 'Підключи мікрофон.', 'Купи мікрофон.', 'Коли я кажу вимкни мікрофон, усе має вимкнутися.', 'Додай кнопку вимкнути мікрофон.', 'Я тоді кажу: вимкни мікрофон.', 'Як вимкнути мікрофон у налаштуваннях?'):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'prompt')

    def test_kept_at_the_end(self):
        self.say('Перевір пошту, чекай.'); self.say('І календар, вимкни мікрофон.'); self.assertEqual(self.sent(), 'Перевір пошту… І календар')
        self.setUp(); self.say('Перевір пошту, чекай.'); self.assertEqual(self.say('Вимкни мікрофон.'), 'muted'); self.assertEqual(self.c.kept, 'Перевір пошту')
        self.c.handle('mod', {'op': 'mute', 'on': False}); self.assertEqual(self.c.state, ('waiting', 'Перевір пошту'))
        self.assertEqual(self.say('Заверши розмову.'), 'quit'); self.assertEqual(self.c.kept, 'Перевір пошту')  # мод покладе в поле вводу

    def queued(self):
        """Що ще прозвучить після останнього обриву."""
        q = list(self.c.sp.q.queue); return [t for g, _, t in q if g == self.c.sp.gen]

    def long_reply(self, end=True):
        self.c.handle('mod', {'op': 'start'}); self.c.handle('mod', {'op': 'say', 'text': 'Перше речення. Друге речення.\n\nНова думка. Її продовження.\n\nОстання думка. '})
        if end: self.c.handle('mod', {'op': 'done'})

    def test_pace(self):
        for t, rate in (('Швидше.', 1.15), ('Жвидше.', 1.15), ('Говори трохи швидше.', 1.15), ('Повільніше, будь ласка.', .85), ('Читай повільніше.', .85)):
            with self.subTest(t):
                self.setUp(); self.long_reply(); self.c.done = {0}; self.assertEqual(self.say(t), 'rate'); self.assertEqual(self.c.sp.rate, rate)
                self.assertTrue(self.c.playing); self.assertEqual(self.queued()[0], 'Друге речення.')  # поточне речення спочатку, з новою швидкістю
        self.say('Говори нормально.'); self.assertEqual(self.c.sp.rate, 1)
        for _ in range(12): self.say('Швидше.')
        self.assertEqual(self.c.sp.rate, 1.7)
        self.setUp(); self.assertEqual(self.say('Швидше.'), 'prompt'); self.setUp(); self.assertEqual(self.say('Говори швидше.'), 'rate'); self.assertTrue(self.c.playing)
        for t in ('Зроби це швидше.', 'Швидше запусти тести.', 'Чому так повільно?'):
            with self.subTest(t): self.setUp(); self.long_reply(); self.assertEqual(self.say(t), 'prompt')

    def test_skip(self):
        self.long_reply(); self.assertEqual(self.say('Пропусти.'), 'skip'); self.assertEqual(self.queued(), ['Нова думка.', 'Її продовження.', 'Остання думка.'])
        self.say('Далее.'); self.assertEqual(self.queued(), ['Остання думка.']); self.say('Пропусти це.'); self.assertFalse(self.c.playing); self.assertEqual(self.c.state[0], 'listening')
        self.setUp(); self.long_reply(); self.c.turn = lambda a: .2; self.assertEqual(self.say('Пропустя.', voiced=3), 'skip')  # коротку команду не плутаємо з шумом
        self.setUp(); self.assertEqual(self.say('Пропусти.'), 'prompt')

    def test_skip_while_written(self):
        self.c.handle('mod', {'op': 'start'}); self.c.handle('mod', {'op': 'say', 'text': 'Перше. Друге. '}); self.assertEqual(self.say('Пропусти.'), 'skip'); self.assertFalse(self.c.playing)
        self.c.handle('mod', {'op': 'say', 'text': 'Третє. \n\nНова думка. '}); self.assertEqual(self.queued(), ['Нова думка.'])
        self.c.handle('mod', {'op': 'done'}); self.c.done = {0}; self.c.check(); self.c.handle('mod', {'op': 'start'}); self.c.handle('mod', {'op': 'say', 'text': 'Наступна відповідь. '}); self.assertEqual(self.queued()[-1], 'Наступна відповідь.')

    def test_status(self):
        for t in ('Що там?', 'Жо там.', 'Ну чта там?', 'Клоде, що там?', 'Що ти робиш?', 'Як там справи?'):
            with self.subTest(t): self.setUp(); self.c.handle('mod', {'op': 'start'}); self.assertEqual(self.say(t), 'status'); self.assertFalse(self.c.cut)
        self.c.handle('mod', {'op': 'tell', 'text': 'Працюю вже дві хвилини. Зараз читаю файли.'}); self.assertTrue(self.c.playing)
        self.assertEqual(self.say('Стоп.'), 'ignored'); self.assertFalse(self.c.playing); self.assertTrue(self.c.busy)  # «стоп» до звіту роботи не скасовує
        self.assertEqual(self.say('Стоп.'), 'abort')
        self.setUp(); self.assertEqual(self.say('Що там?'), 'prompt'); self.setUp(); self.c.handle('mod', {'op': 'start'}); self.assertEqual(self.say('Що там з погодою на завтра?'), 'prompt')

    def test_tell_when_sound_is_off(self):
        self.c.handle('mod', {'op': 'sound', 'on': False}); self.c.handle('mod', {'op': 'tell', 'text': 'Потрібен твій дозвіл.', 'auto': True}); self.assertFalse(self.c.playing)
        self.c.handle('mod', {'op': 'tell', 'text': 'Працюю.'}); self.assertTrue(self.c.playing)

    def asleep(self): self.setUp(); self.c.named = True; self.c.awake_until = 0; self.c.rest(); self.assertEqual(self.c.state[0], 'asleep')

    def test_name_needed(self):
        for t in ('Ти бачив цей фільм?', 'Пропусти мене, будь ласка.', 'Стоп.', 'Я питав у Клода про погоду.', 'Клод сказав, що завтра дощ.', 'Вимкни мікрофон.', 'Чекай.'):
            with self.subTest(t): self.asleep(); self.assertEqual(self.say(t), 'ignored'); self.assertNotIn(t, str(self.out)); self.assertEqual(self.c.state[0], 'asleep')
        for t, sent in (('Клоде, перевір погоду.', 'Перевір погоду.'), ('Клода, перевір погоду.', 'Перевір погоду.'), ('Кло, де перевір погоду.', 'Перевір погоду.'), ('Слухай, Клоде, перевір погоду.', 'Перевір погоду.'),
                        ('І я йому кажу. Клоде, перевір погоду.', 'Перевір погоду.'), ('Перевір погоду, Клоде.', 'Перевір погоду')):
            with self.subTest(t): self.asleep(); self.assertEqual(self.say(t), 'prompt'); self.assertEqual(self.sent(), sent); self.assertTrue(self.c.awake())

    def test_name_alone(self):
        self.asleep(); self.assertEqual(self.say('Клода.'), 'called'); self.assertIn(dict(op='chime'), self.io); self.assertEqual(self.c.state[0], 'listening'); self.assertEqual(self.say('Яка погода?'), 'prompt')
        self.setUp(); self.assertEqual(self.say('Клоде.'), 'prompt')  # без режиму на ім'я це звичайна репліка
        self.asleep(); self.c.handle('mod', {'op': 'start'}); self.say('Клоде.'); self.assertFalse(self.c.cut); self.assertEqual(self.say('Що там?'), 'status')

    def test_sleep_again(self):
        self.asleep(); self.say('Клоде, перевір погоду.'); self.assertEqual(self.say('І на післязавтра.'), 'prompt')
        self.c.handle('mod', {'op': 'start'}); self.c.handle('mod', {'op': 'say', 'text': REPLY}); self.c.handle('mod', {'op': 'done'}); self.c.awake_until = 0; self.finish_reply(); self.assertTrue(self.c.awake())  # після своєї відповіді ще слухаю
        self.c.awake_until = 0; self.c.rest(); self.assertEqual(self.c.state[0], 'asleep'); self.assertEqual(self.say('Це не тобі.'), 'ignored')
        self.say('Клоде, додай на панель кнопку, чекай.'); self.c.awake_until = 0; self.assertTrue(self.c.awake()); self.say('Для світла.'); self.assertEqual(self.sent(), 'Додай на панель кнопку… Для світла.')  # поки думаєш, не засинаю

    def test_asleep_during_reply(self):
        self.asleep(); self.reply(); self.c.awake_until = 0; self.assertEqual(self.say('Мамо, що на вечерю?'), 'ignored'); self.assertTrue(self.c.playing); self.assertNotIn(dict(op='pause'), self.io)
        self.assertEqual(self.say('Стоп.'), 'abort'); self.assertFalse(self.c.playing)
        self.asleep(); self.reply(); self.c.awake_until = 0; self.finish_reply(); self.assertFalse(self.c.awake())  # відповідь прозвучала уві сні: чужої розмови не слухаю

    def test_name_mode_switch(self):
        for t in ("Відгукуйся на ім'я.", "Відгукуйся тільки на своє ім'я.", "Увімкни режим на ім'я.", 'Клоде, відгукуйся на імя.'):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'named'); self.assertTrue(self.c.named); self.assertTrue(self.c.awake())
        for t in ('Слухай завжди.', "Не відгукуйся на ім'я.", "Вимкни режим на ім'я.", 'Клоде, слухай мене завжди.'):
            with self.subTest(t): self.setUp(); self.c.named = True; self.c.wake(); self.assertEqual(self.say(t), 'named'); self.assertFalse(self.c.named)
        for t in ("Додай режим на ім'я.", 'Слухай, а завжди так було?'):
            with self.subTest(t): self.setUp(); self.assertEqual(self.say(t), 'prompt')


if __name__ == '__main__': unittest.main()
