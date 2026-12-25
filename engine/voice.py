"""Керує розмовою: кінець думки, перебивання, озвучення. JSON-рядки: stdin від мода, stdout до мода."""
import base64, difflib, fcntl, json, os, queue, re, subprocess, sys, threading, time, warnings
warnings.filterwarnings('ignore')
os.environ.setdefault('HF_HUB_DISABLE_TELEMETRY', '1'); os.environ.setdefault('HF_HUB_OFFLINE', '1'); os.environ.setdefault('TQDM_DISABLE', '1')
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
OUT = os.fdopen(os.dup(1), 'w', buffering=1); os.dup2(2, 1)  # бібліотеки не засмічують протокол
_lock = threading.Lock()
T0 = time.time()
TEST = '--file' in sys.argv
HELPER_ARGS = os.environ.get('VOICEIO_ARGS', '').split()  # лише для перевірок: --levels 1, --gate, --echo


def tuned():
    """Поріг луни, підібраний для цього Mac (tune.py). Без файла чи з хибним файлом діють звичайні значення."""
    try:
        with open(os.path.join(HERE, '..', 'tuning.json')) as f: t = json.load(f)
        g, s = float(t['gate']), float(t['settle'])
        return ['--gate', str(g), '--settle', str(s)] if -60 <= g <= -10 and 1 <= s <= 5 else []
    except (OSError, ValueError, KeyError, TypeError): return []


def emit(**o):
    if TEST: o['t'] = round(time.time() - T0, 2)
    with _lock: OUT.write(json.dumps(o, ensure_ascii=False) + '\n')


ACK = {'угу', 'ага', 'мгм', 'ммм', 'гм', 'хм', 'так', 'ну', 'ок', 'окей', 'ясно', 'добре', 'зрозуміло', 'зрозумів', 'точно', 'клас', 'супер', 'слухаю', 'е', 'а', 'о', 'м', 'та'}
STOP = {'стоп', 'stop', 'зупинись', 'зупинися', 'досить', 'помовчи', 'стій', 'тихо', 'замовкни', 'чекай', 'зачекай', 'почекай', 'хвилинку'}
QUIT = ('заверши розмову', 'завершити розмову', 'закінчи розмову', 'закінчити розмову', 'кінець розмови', 'вимкни мікрофон')
# «Повтори», «повтори ще раз, будь ласка»: лише такі слова. «Повтори це простіше» – уже прохання до Claude.
AGAIN = {'ще', 'раз', 'разок', 'будь', 'ласка', 'прошу', 'мені', 'це', 'останнє', 'останню', 'повідомлення', 'відповідь', 'а', 'ну', 'можеш', 'давай', 'клод', 'клоде', 'еще', 'ещё', 'пожалуйста', 'будласка', 'будьласка'}
SILENCE_MAX = 2300  # мс тиші, після яких репліка завершена в будь-якому разі


def by_number(v):
    try: return json.load(open(os.path.join(HERE, 'voices.json'))).get(str(v), v)
    except OSError: return v


def is_repeat(w):
    said = [i for i in w if i not in AGAIN]
    if len(said) != 1 or len(w) > 7: return False
    # За початком слова: розпізнавання часом пише «повторы» чи «повторі».
    return said[0].startswith('повтор') or (said[0] in ('прочитай', 'скажи') and 'ще' in w and 'раз' in w)


words = lambda t: re.findall(r"\w[\w'’]*", t.lower())  # самотній апостроф чи крапка – не слово
CYRILLIC = re.compile('[а-яіїєґё]', re.I)
SHORT_LATIN = {'ok', 'no', 'go', 'hi'}
AFTER_REPLY = 2.0  # секунд після відповіді, коли її луна ще можлива


def is_command(w):
    low = ' '.join(w)
    return 'stop' in w or w[0] in STOP or is_repeat(w) or (len(w) <= 6 and any(q in low for q in QUIT))


def is_noise(text, w):
    """Уривок, з якого розпізнавання вигадало дві латинські літери («Ye'.»). Числа й абревіатури не чіпаємо."""
    letters = ''.join(i for i in ''.join(w) if i.isalpha())
    return (len(w) <= 2 and 0 < len(letters) <= 2 and not CYRILLIC.search(text) and not text.isupper()
            and not any(c.isdigit() for c in text) and letters not in SHORT_LATIN)


def is_echo(text, w, spoken):
    """Власний голос із динаміків: кілька слів без кирилиці або шматок того, що щойно звучало."""
    if len(w) <= 3 and not CYRILLIC.search(text): return True
    if len(w) < 3: return False
    said = words(spoken)
    run = difflib.SequenceMatcher(None, w, said, autojunk=False).find_longest_match(0, len(w), 0, len(said)).size
    return run >= .8 * len(w)


class Speaker(threading.Thread):
    """Черга речень до HolosTTS. Кожне речення грає шматками, щоб перший звук був одразу."""
    def __init__(self, conv, voice):
        super().__init__(daemon=True); self.c = conv; self.voice = voice; self.q = queue.Queue(); self.gen = 0; self.next = 0

    def load(self):
        from ukrainian_word_stress import Stressifier
        from ipa_uk import ipa
        from holos_mlx import HolosTTS
        import numpy as np
        self.np = np; self.stress = Stressifier(); self.ipa = ipa; self.m = HolosTTS()
        if self.voice not in self.m.list_voices(): self.voice = self.m.list_voices()[0]
        for s in ('Привіт, я готовий.', 'Перевіряю довше речення, щоб перша відповідь не затримувалася.'):
            for _ in self.m.stream(self.phonemes(s), voice=self.voice): pass

    def phonemes(self, s):
        try: s = self.stress(s)
        except Exception: pass
        return self.ipa(s)

    def run(self):
        self.load(); self.c.inbox.put(('tts_ready', None))
        while True:
            gen, sid, text = self.q.get()
            if gen != self.gen: continue
            try:
                got = False
                for ch in self.m.stream(self.phonemes(text), voice=self.voice):
                    if gen != self.gen: break
                    self.send(self.np.asarray(ch, dtype='float32').ravel(), sid, gen); got = True
                if got and gen == self.gen: self.send(self.np.zeros(int(.12 * 24000), 'float32'), sid, gen, last=True)
                elif gen == self.gen: self.c.inbox.put(('skipped', sid))
            except Exception as e:
                emit(ev='log', message=f'озвучення: {e!r}: {text[:80]}'); self.c.inbox.put(('skipped', sid))

    def send(self, pcm, sid, gen, last=False):
        self.next += 1
        with self.c.guard:
            if gen != self.gen: return
            self.c.chunks[self.next] = (sid, last)
            self.c.io_send(op='play', id=self.next, pcm=base64.b64encode(pcm.tobytes()).decode())


class Turn:
    """smart-turn v3: чи звучить репліка завершеною."""
    def load(self):
        import glob, onnxruntime as ort
        from transformers import WhisperFeatureExtractor
        p = glob.glob(os.path.expanduser('~/.cache/huggingface/hub/models--pipecat-ai--smart-turn-v3/snapshots/*/smart-turn-v3.2-cpu.onnx'))[0]
        o = ort.SessionOptions(); o.intra_op_num_threads = 2
        self.s = ort.InferenceSession(p, o, providers=['CPUExecutionProvider']); self.f = WhisperFeatureExtractor(chunk_length=8)
        import numpy as np; self.np = np; self(np.zeros(16000, 'float32'))

    def __call__(self, a):
        n = 8 * 16000; a = a[-n:]; a = self.np.pad(a, (n - len(a), 0))
        x = self.f(a, sampling_rate=16000, return_tensors='np', padding='max_length', max_length=n, truncation=True, do_normalize=True).input_features.astype('float32')
        return float(self.s.run(None, {'input_features': x})[0].ravel()[0])


class Conversation:
    def __init__(self, voice):
        self.inbox = queue.Queue(); self.guard = threading.RLock()
        self.chunks = {}; self.sent = []; self.done = set(); self.playing = False
        self.cut = False; self.ended = True; self.busy = False; self.muted = False; self.quiet = False
        self.u = None; self.turn = Turn(); self.sp = Speaker(self, voice); self.split = self._splitter()
        self.state = None; self.ready = set(); self.held = None
        self.spoken = ''; self.quiet_at = -1e9; self.skip = None

    def _splitter(self):
        from text_uk import Sentences
        return Sentences()

    # --- мікрофон і динаміки
    def start(self):
        self.set('loading')
        args = [os.path.join(HERE, '..', 'helper', '.build', 'release', 'VoiceIO')] + (['--file', '1'] if TEST else []) + (HELPER_ARGS or ([] if TEST else tuned()))
        self.io = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._read, args=(self.io.stdout, 'io'), daemon=True).start()
        threading.Thread(target=self._read, args=(sys.stdin, 'mod'), daemon=True).start()
        threading.Thread(target=lambda: (self.turn.load(), self.inbox.put(('turn_ready', None))), daemon=True).start()
        self.sp.start()

    def _read(self, f, who):
        for line in f:
            try: self.inbox.put((who, json.loads(line)))
            except ValueError: pass
        self.inbox.put(('closed', who))

    def io_send(self, **o):
        with self.guard:
            try: self.io.stdin.write(json.dumps(o) + '\n')
            except (BrokenPipeError, ValueError): pass

    def set(self, s, text=''):
        if (s, text) != self.state: self.state = (s, text); emit(ev='state', state=s, text=text)

    def rest(self):
        """Стан, коли людина мовчить."""
        if self.muted: self.set('muted')
        elif self.playing: self.set('speaking')
        elif self.busy: self.set('thinking')
        else: self.set('listening')

    # --- озвучення
    def say(self, delta, final=False):
        if self.cut: return
        for s in self.split.push(delta, final):
            if self.quiet: continue  # звук вимкнено: текст лишається тільки на екрані
            sid = len(self.sent); self.sent.append(s); self.playing = True; self.sp.q.put((self.sp.gen, sid, s))
        self.ended = final
        if self.u is None: self.rest()

    def heard_now(self):
        """Що вже прозвучало або звучить зараз, без речень, які ще в черзі."""
        return ' '.join(s for i, s in enumerate(self.sent) if i <= len(self.done))

    def silence(self):
        """Замовкнути. Повертає останнє, що людина встигла почути."""
        with self.guard:
            self.sp.gen += 1; self.io_send(op='stop'); self.chunks.clear()
        heard = [s for i, s in enumerate(self.sent) if i in self.done]
        now = next((s for i, s in enumerate(self.sent) if i not in self.done), '')
        was = self.playing
        if was: self.spoken = self.heard_now(); self.quiet_at = time.monotonic()
        self.sent = []; self.done = set(); self.playing = False; self.split = self._splitter()
        return (' '.join(heard)[-240:], now) if was else None

    def repeat(self, text):
        """Прочитати відповідь спочатку. Якщо вона ще пишеться, продовження долучиться саме."""
        streaming = self.busy and not self.ended and not self.cut
        self.silence(); parts = self.split.push(text or 'Поки що немає чого повторювати.', not streaming)
        for s in parts:
            sid = len(self.sent); self.sent.append(s); self.playing = True; self.sp.q.put((self.sp.gen, sid, s))
        if self.u is None: self.rest()

    def nearly_done(self): return self.ended and len(self.sent) - len(self.done) <= 1

    # --- репліка людини
    def hear(self, e):
        k = e['ev']; u = e.get('u')
        if k == 'voice':
            if self.muted: self.skip = u; return
            if u == self.skip: return  # почалося ще з вимкненим мікрофоном
            if self.u is None or self.u['id'] != u:
                near = self.playing or time.monotonic() - self.quiet_at < AFTER_REPLY
                self.u = dict(id=u, p=None, text=None, ms=0, over=self.playing, near=near, len=0)
            if self.playing:
                if e['n'] == 1: self.io_send(op='duck', on=True)
                elif e['n'] == 2: self.io_send(op='pause'); emit(ev='barge')
            elif self.busy: self.io_send(op='pause')  # відповідь, що саме надійшла, почекає
            if e['n'] >= 2 or not self.playing: self.set('hearing')
            return
        if self.muted or u == self.skip:
            if k == 'pause': self.io_send(op='finish', u=u)
            return
        if self.u is None or self.u['id'] != u: return
        if k == 'more': self.u.update(p=None, text=None, ms=0, len=0)
        elif k == 'pause':
            import numpy as np
            a = np.frombuffer(base64.b64decode(e['pcm']), 'float32'); self.u.update(p=self.turn(a), voiced=e['voiced'])
        elif k == 'text':
            if e['len'] < self.u['len'] or self.u['p'] is None: return
            self.u.update(text=e['text'].strip(), len=e['len'], asr=e.get('ms')); self.set('hearing', self.u['text'])
        elif k == 'silence': self.u['ms'] = e['ms']
        self.decide()

    def decide(self):
        x = self.u
        if not x or x['text'] is None or x['p'] is None: return
        w = words(x['text'])
        halt = len(w) <= 3 and bool(w) and (w[0] in STOP or (len(w) == 1 and (
            w[0].startswith('стоп') or (self.playing and w[0] in ('топ', 'топа', 'топо')))))  # тихе «с» на початку губиться
        if w and not halt:
            # Що впевненіша модель, то коротша пауза; одне-два слова («Привіт…») часто мають продовження.
            need = SILENCE_MAX if x['p'] < .5 else 1024 if x['p'] < .8 or len(w) <= 2 or x['voiced'] > 16 else 768
            # Нерозбірливий короткий звук поверх відповіді: не репліка.
            if self.playing and x['p'] < .5 and x['voiced'] <= 5 and len(w) <= 3: need, w = 768, []
            if x['ms'] < need: return
        self.u = None; self.io_send(op='finish', u=x['id'])
        over = self.playing
        junk = bool(w) and not halt and not is_command(w) and (
            is_noise(x['text'], w) or (x['near'] and is_echo(x['text'], w, self.heard_now() if over else self.spoken)))
        if not w or junk or (over and len(w) <= 3 and all(i in ACK for i in w) and not self.nearly_done()):
            self.io_send(op='duck', on=False); self.io_send(op='resume')
            emit(ev='ignored', text=x['text']); return self.rest()
        low = ' '.join(w)
        if any(q in low for q in QUIT) and len(w) <= 6: emit(ev='quit'); return
        if is_repeat(w): emit(ev='repeat', text=x['text']); return  # текст відповіді знає мод, він надішле op=repeat
        cut = self.silence()
        if cut is None: self.io_send(op='resume')
        if halt and (over or self.busy):
            self.cut = True; emit(ev='abort', text=x['text']); return self.rest()
        self.cut = self.busy; self.busy = True  # решту старої відповіді вже не читаємо
        emit(ev='prompt', text=x['text'], p=round(x['p'], 2), wait=x['ms'], asr=x.get('asr'), heard=cut[0] if cut else None, cut=cut[1] if cut else None)
        self.set('thinking', x['text'])

    # --- події
    def handle(self, who, e):
        if who in ('tts_ready', 'turn_ready') or (who == 'io' and e['ev'] == 'ready'):
            self.ready.add(who)
            if len(self.ready) == 3: emit(ev='ready', voice=self.sp.voice, voices=self.sp.m.list_voices()); self.chime(); self.rest()
        elif who == 'skipped': self.done.add(e); self.check()
        elif who == 'closed':
            if e == 'io' : emit(ev='fatal', message='Модуль мікрофона зупинився.')
            raise SystemExit
        elif who == 'io':
            k = e['ev']
            if k == 'played':
                with self.guard: sid, last = self.chunks.pop(e['id'], (None, False))
                if last: self.done.add(sid); self.check()
            elif k == 'fatal': emit(ev='fatal', message=e['message']); raise SystemExit
            elif k == 'error': emit(ev='log', message=e['message'])
            elif k in ('echo', 'level'):
                if TEST or HELPER_ARGS: emit(**e)
            elif len(self.ready) == 3: self.hear(e)
        elif who == 'mod':
            op = e.get('op')
            if op == 'start': self.busy = True; self.cut = False; self.split = self._splitter(); self.u is None and self.rest()
            elif op == 'say': self.say(e['text'])
            elif op == 'end': self.say('', True)
            elif op == 'done': self.say('', True); self.busy = False; self.cut = False; self.u is None and self.rest()
            elif op == 'repeat': self.repeat(e.get('text', ''))
            elif op == 'hush': self.silence(); self.cut = self.busy; self.rest()
            elif op == 'mute':
                self.muted = e['on']
                if self.u: self.skip = self.u['id']; self.io_send(op='finish', u=self.skip); self.io_send(op='resume')
                self.u = None
                self.rest()
            elif op == 'sound':
                self.quiet = not e['on']
                if self.quiet: self.silence()
                self.u is None and self.rest()
            elif op == 'voice' and hasattr(self.sp, 'm'):
                n = by_number(e['name'])
                if n in self.sp.m.list_voices(): self.sp.voice = n; emit(ev='voice', name=str(e['name'])); self.say('Тепер я говорю цим голосом.', True)
            elif op == 'say_file': self.io_send(op='say_file', path=e['path'])
            elif op == 'quit': raise SystemExit

    def chime(self):
        """Дві м'які висхідні ноти: мікрофон уже слухає."""
        import numpy as np
        out = np.zeros(int(.6 * 24000), 'float32')
        for hz, at in ((659.3, 0), (987.8, .13)):
            x = np.arange(len(out) - int(at * 24000)) / 24000
            out[int(at * 24000):] += (.16 * np.sin(2 * np.pi * hz * x) * np.exp(-x * 9) * np.minimum(1, x / .008)).astype('float32')
        out[-480:] *= np.linspace(1, 0, 480, dtype='float32')
        self.io_send(op='play', id=0, pcm=base64.b64encode(out.tobytes()).decode())

    def check(self):
        if self.playing and len(self.done) >= len(self.sent):
            self.spoken = self.heard_now(); self.quiet_at = time.monotonic()
            self.playing = False; self.sent = []; self.done = set()
            if self.u is None: self.rest()

    def loop(self):
        try:
            while True: self.handle(*self.inbox.get())
        except (SystemExit, KeyboardInterrupt): pass
        finally: self.io.terminate(); emit(ev='closed'); os._exit(0)


if __name__ == '__main__':
    lock = open(os.path.join(HERE, '.lock'), 'w')
    if not TEST:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: emit(ev='fatal', message='Голос уже ввімкнено в іншій сесії.'); sys.exit(1)
    v = sys.argv[sys.argv.index('--voice') + 1] if '--voice' in sys.argv else '7'
    c = Conversation(by_number(v)); c.start(); c.loop()
