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
# «Чекай» у кінці фрази: думка ще не скінчена, сказане притримуємо й долучаємо до продовження.
WAIT = {'чекай', 'зачекай', 'почекай', 'чекайте', 'зачекайте', 'почекайте'}
MOMENT = {'секунду', 'секундочку', 'хвилинку', 'хвильку'}
WAIT_MORE = MOMENT | {'трохи', 'трошки', 'ще', 'що', 'поки', 'я', 'думаю', 'подумаю', 'будь', 'ласка', 'клод', 'клоде'}
STOP = {'стоп', 'stop', 'зупинись', 'зупинися', 'досить', 'помовчи', 'стій', 'тихо', 'замовкни', 'хвилинку'} | WAIT
# «Вимкни мікрофон» і «заверши розмову» в кінці фрази: сказане перед цим іде до Claude, а тоді виконується команда.
QUIT = {**dict.fromkeys(('вимкни', 'вимкну', 'вимикай', 'вимкніть', 'виключи', 'відключи'), 'мікрофон'),
        **dict.fromkeys(('заверши', 'завершуй', 'завершуємо', 'завершимо', 'закінчи', 'закінчуй', 'закінчуємо'), 'розмов'), 'кінець': 'розмов'}
QUIT_SHORT = {'вимкнути': 'мікрофон', 'завершити': 'розмов', 'закінчити': 'розмов'}  # лише окремою короткою фразою
POLITE = {'будь', 'ласка', 'прошу', 'дякую', 'клод', 'клоде', 'все', 'і', 'й', 'та'}
BYE = ACK | POLITE | {'я', 'усе', 'на', 'сьогодні', 'до', 'побачення', 'бувай', 'спасибі', 'тоді', 'ладно', 'гаразд', 'давай', 'тепер', 'зараз', 'можеш', 'можна', 'вже', 'просто', 'поки'}
# «Не чекай», «на слово чекай», «коли я кажу вимкни мікрофон»: це про команду, а не команда.
MENTION = {'не', 'кажу', 'скажу', 'казати', 'сказати', 'слово', 'слова'}
QUIT_MENTION = MENTION | {'команда', 'команду', 'команди', 'фраза', 'фразу', 'кнопка', 'кнопку', 'кнопки'}
# «Повтори», «повтори ще раз, будь ласка»: лише такі слова. «Повтори це простіше» – уже прохання до Claude.
AGAIN = {'ще', 'раз', 'разок', 'будь', 'ласка', 'прошу', 'мені', 'це', 'останнє', 'останню', 'повідомлення', 'відповідь', 'а', 'ну', 'можеш', 'давай', 'клод', 'клоде', 'еще', 'ещё', 'пожалуйста', 'будласка', 'будьласка'}
NAME = {'клоди', 'клода', 'клод', 'клоти', 'клауди', 'клауд', 'cloud', 'claude'}  # як розпізнавання чує «Клоде»
AWAKE = 15  # секунд тиші, після яких у режимі на ім'я знову чекаємо на ім'я
RATES = (.7, .85, 1, 1.15, 1.3, 1.5, 1.7)
SMALL = {'клоди', 'клод', 'будь', 'ласка', 'ну', 'а', 'трохи', 'трошки', 'щи', 'давай', 'можиш', 'прошу', 'слухай', 'мини'}  # слова, що не змінюють команди
NAMED = "(видгукуйся|видгукуватися|риагуй|риагувати|видповидай|слухай|прокидайся)( тильки| лиши| лиш)? на (мо[иє] |сво[иє] |тво[иє] )?имя"
NAMED_OFF = re.compile(f"(ни|пиристань) {NAMED}|(вимкни|вимкну|виключи|прибири) рижим (на |з |по )?им(я|ини)|(слухай|видгукуйся)( мини)? (завжди|постийно)")
NAMED_ON = re.compile(f"{NAMED}|(в?вимкни|увимкни|включи) рижим (на |з |по )?им(я|ини)")
FASTER = re.compile(r"[шж]и?в[иу]дши+|скориши|[шж]видко")
SLOWER = re.compile(r"повильниши|помалиши|повильно")
USUAL = re.compile(r"(нормальн|звичайн|звичн)(о|а|у|ою)")
READ = {'говори', 'читай', 'кажи', 'розмовляй', 'говорити', 'читати'}
SKIP = re.compile("(пропуст(и|я|ь|ити)|пропускай)( ци| цих?| абзац| ричиння| думку| дали)?|дали+|дальши|наступни")
STATUS = re.compile("(д?жо|що|шо|чо|шта|чта|что|як) там( зараз| у тиби| справи| робота| з роботою)?|що (ти )?(зараз )?робиш( зараз)?|на чому (ти )?(зараз )?(зупинився|працюєш)|(який )?статус")
SILENCE_MAX = 2300  # мс тиші, після яких репліка завершена в будь-якому разі


def by_number(v):
    try: return json.load(open(os.path.join(HERE, 'voices.json'))).get(str(v), v)
    except OSError: return v


def is_repeat(w):
    said = [i for i in w if i not in AGAIN]
    if len(said) != 1 or len(w) > 7: return False
    # За початком слова: розпізнавання часом пише «повторы» чи «повторі».
    return said[0].startswith('повтор') or (said[0] in ('прочитай', 'скажи') and 'ще' in w and 'раз' in w)


WORD = re.compile(r"\w[\w'’]*")  # самотній апостроф чи крапка – не слово
words = lambda t: WORD.findall(t.lower())
CYRILLIC = re.compile('[а-яіїєґё]', re.I)
SHORT_LATIN = {'ok', 'no', 'go', 'hi'}
AFTER_REPLY = 2.0  # секунд після відповіді, коли її луна ще можлива


def fold(i):
    """Розпізнавання плутає и, і та е: «вемкну микрофон», «чикай», «шикай». Для команд це те саме слово."""
    return i.translate({ord('і'): 'и', ord('е'): 'и'})


WAIT_HEARD = re.compile('(за|по)?[чш]икай(ти)?')
QUIT_HEARD, QUIT_SHORT_HEARD = ({fold(k): fold(v) for k, v in d.items()} for d in (QUIT, QUIT_SHORT))



def like(i, samples, wrong):
    """Чи це один зі зразків, почутий з кількома чужими літерами. Довжина та сама, тож «ввімкни» не стане «вимкни»."""
    return any(len(i) == len(v) and sum(a != b for a, b in zip(i, v)) <= wrong for v in samples)


def core(w):
    """Команда без ввічливих слів, з вирівняними літерами й без апострофів."""
    return ' '.join(i for i in (re.sub("['’]", '', fold(j)) for j in w) if i not in SMALL)


def named_order(w):
    """True – «відгукуйся на ім'я», False – «слухай завжди», None – не про це."""
    if len(w) > 7: return None
    c = ' '.join(re.sub("['’]", '', fold(j)) for j in w if fold(j) not in ('клоди', 'клод', 'будь', 'ласка', 'ну', 'а'))
    return False if NAMED_OFF.fullmatch(c) else True if NAMED_ON.fullmatch(c) else None


def pace_order(w, reading):
    """1 – швидше, -1 – повільніше, 0 – звичайна швидкість. Поза читанням потрібне дієслово: «говори швидше»."""
    if len(w) > 6: return None
    c = core(w).split(); verb = [i for i in c if i in READ]; rest = [i for i in c if i not in READ]
    if len(rest) == 2 and USUAL.fullmatch(rest[0]) and rest[1] == 'швидкисть': return 0
    if len(rest) != 1 or not (verb or reading): return None
    if FASTER.fullmatch(rest[0]): return 1
    if SLOWER.fullmatch(rest[0]): return -1
    return 0 if verb and USUAL.fullmatch(rest[0]) else None


is_skip = lambda w: len(w) <= 5 and bool(SKIP.fullmatch(core(w)))
is_status = lambda w: len(w) <= 6 and bool(STATUS.fullmatch(core(w)))


def name_at(text, w):
    """Де в репліці звертання «Клоде»: (перше слово, слово після нього). «Питав у Клода» і «Клод сказав» – не звертання."""
    marks = [m.end() for m in WORD.finditer(text)]
    for i, j in enumerate(w):
        n = i + 1
        if i + 1 < len(w) and j == 'кло' and fold(w[i + 1]) == 'ди': n = i + 2
        elif fold(j) not in NAME: continue
        if n - i == 2 or fold(j) == 'клоди': return i, n
        if i <= 1 and (len(w) == 1 or (n < len(w) and text[marks[i]:marks[i] + 1] in tuple(',.!?'))): return i, n
    return None


def without_name(text, at, asleep):
    """Прохання без звертання. Уві сні слухаємо лише те, що після імені, або все, коли ім'я наприкінці."""
    spans = [m.span() for m in WORD.finditer(text)]; i, n = at
    if n >= len(spans): return text[:spans[i][0]].rstrip(' ,;:–—-') if i else ''
    if i and not asleep: return text
    left = text[spans[n][0]:]; return left[:1].upper() + left[1:]


def wait_at(w):
    """З якого слова починається кінцеве «чекай» («…, зачекай, я ще думаю»). None – його немає."""
    if w and all(i in MOMENT for i in w): return 0
    n = len(w)
    while n and (WAIT_HEARD.fullmatch(fold(w[n - 1])) or w[n - 1] in WAIT_MORE): n -= 1
    n = next((i for i in range(n, len(w)) if WAIT_HEARD.fullmatch(fold(w[i]))), None)
    if n is None or (n and w[n - 1] in MENTION): return None
    return 0 if all(i in ACK for i in w[:n]) else n  # «ну чекай» – теж саме лише «чекай»


def quit_at(w):
    """З якого слова починається кінцеве «вимкни мікрофон» чи «заверши розмову» і чи завершує воно розмову."""
    # Коротка команда поверх відповіді чується найгірше: «бемк на микрофон».
    if len(w) <= 3 and like(fold(''.join(w)), ('вимкнимикрофон', 'вимкнумикрофон'), 2): return 0, False
    at, ends, n = None, False, len(w)
    while True:
        while n and w[n - 1] in POLITE: n -= 1
        if n < 2: break
        verb = fold(w[n - 2]); verb = 'вимкни' if like(verb, ('вимкни', 'вимкну'), 1) else verb; noun = QUIT_HEARD.get(verb) or (len(w) <= 4 and QUIT_SHORT_HEARD.get(verb))
        if not noun or not fold(w[n - 1]).startswith(noun) or (n > 2 and w[n - 3] in QUIT_MENTION): break
        n -= 2; at = n; ends = ends or noun == 'розмов'
    if at and w[at - 1] in ('і', 'й', 'та', 'а'): at -= 1
    return 0 if at and all(i in BYE for i in w[:at]) else at, ends  # «дякую, на сьогодні все» нікуди не надсилаємо


def before(text, n):
    """Текст перед словом номер n, без розділових знаків на стику."""
    return text[:[m.start() for m in WORD.finditer(text)][n]].rstrip(' ,;:–—-«"')


def join(a, b):
    """Притримане й продовження одним текстом."""
    return a + (' ' if a[-1] in '.!?…' else '… ') + b if a and b else a or b


def is_command(w):
    return 'stop' in w or w[0] in STOP or is_repeat(w) or quit_at(w)[0] == 0 or wait_at(w) == 0 or is_skip(w) or pace_order(w, True) is not None or named_order(w) is not None


def is_noise(text, w, conf=1):
    """Шум, з якого розпізнавання вигадало слова. Зітхання давало «100%.» чи «4.» з упевненістю .14–.39,
    сказані числа – від .52; короткі українські слова бувають і на .29. Решта: дві латинські літери («Ye'.»)."""
    if 'продолжение следует' in text.lower(): return True  # відома вигадка моделі, впевненість висока
    if len(w) <= 2 and conf < (.2 if CYRILLIC.search(text) else .45): return True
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
        super().__init__(daemon=True); self.c = conv; self.voice = voice; self.q = queue.Queue(); self.gen = 0; self.next = 0; self.rate = 1.0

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
                for ch in self.m.stream(self.phonemes(text), voice=self.voice, speed=self.rate):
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
    def __init__(self, voice, named=False, rate=1.0):
        self.named = named; self.awake_until = time.monotonic() + AWAKE; self.mine = True; self.aside = False
        self.pars = []
        self.inbox = queue.Queue(); self.guard = threading.RLock()
        self.chunks = {}; self.sent = []; self.done = set(); self.playing = False
        self.cut = False; self.ended = True; self.busy = False; self.muted = False; self.quiet = False
        self.u = None; self.turn = Turn(); self.sp = Speaker(self, voice); self.sp.rate = rate; self.split = self._splitter()
        self.state = None; self.ready = set()
        self.spoken = ''; self.quiet_at = -1e9; self.skip = None
        self.late = None; self.kept = ''; self.kept_cut = None  # притримане через «чекай» і те, на чому перебили відповідь

    def _splitter(self):
        from text_uk import Sentences
        self.skip_par = None; return Sentences()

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
        elif self.kept: self.set('waiting', self.kept)
        elif self.busy: self.set('thinking')
        elif self.awake(): self.set('listening')
        else: self.set('asleep')

    def awake(self): return not self.named or bool(self.kept) or time.monotonic() < self.awake_until

    def wake(self): self.awake_until = time.monotonic() + AWAKE

    def keep(self, text):
        """Мод теж тримає цей текст: якщо розмову завершать, він лишиться в полі вводу."""
        if text != self.kept: self.kept = text; emit(ev='kept', text=text)

    # --- озвучення
    def say(self, delta, final=False):
        if self.cut: return
        for par, s in self.split.push(delta, final):
            if self.quiet or par == self.skip_par: continue  # звук вимкнено: текст лишається тільки на екрані
            self.read(par, s)
        self.ended = final
        if self.u is None: self.rest()

    def read(self, par, s):
        if not self.playing: self.mine = self.awake()
        sid = len(self.sent); self.sent.append(s); self.pars.append(par); self.playing = True; self.aside = False; self.sp.q.put((self.sp.gen, sid, s))

    def tell(self, text):
        """Слова самої програми, а не відповідь Claude."""
        from text_uk import Sentences
        alone = not self.playing
        for _, s in Sentences().push(text, True): self.read(self.split.par, s)
        self.aside = alone
        if self.u is None: self.rest()

    def reread(self, start):
        """Читати далі з речення start: наново озвучити його й усі наступні."""
        with self.guard:
            self.sp.gen += 1; self.io_send(op='stop'); self.chunks.clear()
        self.done = set(range(start))
        for sid in range(start, len(self.sent)): self.sp.q.put((self.sp.gen, sid, self.sent[sid]))
        self.check()

    def current(self): return next((i for i in range(len(self.sent)) if i not in self.done), len(self.sent))

    def skip_thought(self):
        i = self.current(); par = self.pars[i] if i < len(self.pars) else None
        self.skip_par = par  # решта цього абзацу, якщо він ще пишеться
        self.reread(next((k for k in range(i, len(self.sent)) if self.pars[k] != par), len(self.sent)))

    def pace(self, step):
        near = min(range(len(RATES)), key=lambda i: abs(RATES[i] - self.sp.rate))
        self.sp.rate = 1.0 if step == 0 else RATES[max(0, min(len(RATES) - 1, near + step))]; emit(ev='rate', rate=self.sp.rate)
        if self.playing: self.reread(self.current())
        else: self.io_send(op='resume'); self.tell('Добре, говоритиму так.')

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
        self.sent = []; self.pars = []; self.done = set(); self.playing = self.aside = False; self.split = self._splitter()
        return (' '.join(heard)[-240:], now) if was else None

    def repeat(self, text):
        """Прочитати відповідь спочатку. Якщо вона ще пишеться, продовження долучиться саме."""
        streaming = self.busy and not self.ended and not self.cut
        self.silence(); parts = self.split.push(text or 'Поки що немає чого повторювати.', not streaming)
        for par, s in parts: self.read(par, s)
        if self.u is None: self.rest()

    def nearly_done(self): return self.ended and len(self.sent) - len(self.done) <= 1

    # --- репліка людини
    def hear(self, e):
        k = e['ev']; u = e.get('u')
        if e.get('last'): return self.last_words(e)
        if k == 'voice':
            if self.muted: self.skip = u; return
            if u == self.skip: return  # почалося ще з вимкненим мікрофоном
            if self.u is None or self.u['id'] != u:
                near = self.playing or time.monotonic() - self.quiet_at < AFTER_REPLY
                self.u = dict(id=u, p=None, text=None, ms=0, over=self.playing, near=near, len=0, asleep=not self.awake())
            if self.playing:
                if e['n'] == 1: self.io_send(op='duck', on=True)
                elif e['n'] == 2 and not self.u['asleep']: self.io_send(op='pause'); emit(ev='barge')
            elif self.busy and not self.u['asleep']: self.io_send(op='pause')  # відповідь, що саме надійшла, почекає
            if not self.u['asleep'] and (e['n'] >= 2 or not self.playing): self.set('hearing', self.kept)
            return
        if self.muted or u == self.skip:
            if k == 'pause': self.io_send(op='finish', u=u)
            return
        if self.u is None or self.u['id'] != u: return
        if k == 'more': self.u.update(p=None, text=None, ms=0, len=0)
        elif k == 'pause': self.u.update(p=self.whole(e), voiced=e['voiced'])
        elif k == 'text':
            if e['len'] < self.u['len'] or self.u['p'] is None: return
            self.u.update(text=e['text'].strip(), len=e['len'], asr=e.get('ms'), conf=e.get('conf', 1))
            if not self.u['asleep']: self.set('hearing', join(self.kept, self.u['text']))
        elif k == 'silence': self.u['ms'] = e['ms']
        self.decide()

    def whole(self, e):
        import numpy as np
        return self.turn(np.frombuffer(base64.b64decode(e['pcm']), 'float32'))

    def last_words(self, e):
        """Мікрофон вимкнули посеред репліки: сказане до того все одно йде до Claude."""
        x = self.late
        if not x or x['id'] != e['u']: return
        if e['ev'] == 'pause': x.update(p=self.whole(e), voiced=e['voiced'])
        elif e['ev'] == 'text':
            x.update(text=e['text'].strip(), asr=e.get('ms'), conf=e.get('conf', 1), ms=SILENCE_MAX)
            self.late = None; now, self.u = self.u, x; self.decide(); self.u = now

    def decide(self):
        x = self.u
        if not x or x['text'] is None or x['p'] is None: return
        w = words(x['text']); at = name_at(x['text'], w); called = False
        if x['asleep'] and at is None and not (x['over'] and w and is_command(w)):
            self.u = None; self.io_send(op='finish', u=x['id']); self.io_send(op='duck', on=False); self.io_send(op='resume')
            emit(ev='ignored', text=''); return self.rest()  # розмова не зі мною: ні тексту на екрані, ні запису
        if at:
            text = without_name(x['text'], at, x['asleep']); called = not text and self.named
            if x['asleep']: self.set('hearing', x['text'])
            if text or called: x = {**x, 'text': text}; w = words(text)
        if called:
            if x['ms'] < 768: return
            self.u = None; self.io_send(op='finish', u=x['id']); self.wake()
            self.hush() if self.playing else self.io_send(op='resume')
            self.chime(called=True)
            emit(ev='called'); return self.rest()
        halt = len(w) <= 3 and bool(w) and (w[0] in STOP or (len(w) == 1 and (
            w[0].startswith('стоп') or (self.playing and w[0] in ('топ', 'топа', 'топо')))))  # тихе «с» на початку губиться
        wait = wait_at(w); leave, ends = quit_at(w)
        if wait == 0: halt = self.playing or self.busy
        if w and not halt:
            # Що впевненіша модель, то коротша пауза; одне-два слова («Привіт…») часто мають продовження.
            need = SILENCE_MAX if x['p'] < .5 else 1024 if x['p'] < .8 or len(w) <= 2 or x['voiced'] > 16 else 768
            if wait is not None: need = 768  # «чекай» само каже, що далі буде пауза
            if self.playing and (is_skip(w) or pace_order(w, True) is not None): need = 512
            # Нерозбірливий короткий звук поверх відповіді: не репліка.
            if self.playing and x['p'] < .5 and x['voiced'] <= 5 and len(w) <= 3 and not is_command(w): need, w = 768, []
            if x['ms'] < need: return
        self.u = None; self.io_send(op='finish', u=x['id'])
        over = self.playing
        junk = bool(w) and not halt and not is_command(w) and (
            is_noise(x['text'], w, x.get('conf', 1)) or (x['near'] and is_echo(x['text'], w, self.heard_now() if over else self.spoken)))
        if not w or junk or (over and len(w) <= 3 and all(i in ACK for i in w) and not self.nearly_done()):
            self.io_send(op='duck', on=False); self.io_send(op='resume')
            emit(ev='ignored', text=x['text']); return self.rest()
        self.wake()
        text = x['text']
        if leave is not None:
            if leave: self.prompt(x, join(self.kept, before(text, leave)), last=ends)
            if ends: emit(ev='quit'); return
            self.muted = True  # відповідь звучить далі, а ввімкнути мікрофон можна лише кнопкою
            if not leave: self.io_send(op='duck', on=False); self.io_send(op='resume')
            emit(ev='muted'); return self.rest()
        if is_repeat(w): emit(ev='repeat', text=text); return  # текст відповіді знає мод, він надішле op=repeat
        order, pace = named_order(w), pace_order(w, over or x['near'])
        if order is not None:
            if over: self.silence()
            else: self.io_send(op='resume')
            self.named = order; emit(ev='named', on=order)
            return self.tell("Добре. Тепер відгукуюся лише на ім'я." if order else 'Добре, знову слухаю завжди.')
        if pace is not None: self.pace(pace); return self.u is None and self.rest()
        if over and is_skip(w): emit(ev='skip', text=text); self.skip_thought(); return self.u is None and self.rest()
        if self.busy and not over and is_status(w):
            self.io_send(op='resume'); emit(ev='status', text=text); return self.rest()  # що саме робиться, знає мод, він надішле op=tell
        # Поки думка притримана, «ну…» чи «так…» її не надсилають.
        if (wait and not halt) or (self.kept and not over and (wait == 0 or all(i in ACK for i in w))):
            self.hush(); self.keep(join(self.kept, before(text, wait) if wait else '' if wait == 0 else text)); return self.rest()
        if halt and over and self.aside: self.silence(); emit(ev='ignored', text=text); return self.rest()  # «стоп» до слів програми роботи не скасовує
        if halt and (over or self.busy or self.kept):
            self.hush()
            if wait is None: self.keep(''); self.kept_cut = None  # «стоп» відкидає і притримане
            emit(ev='abort', text=text); return self.rest()
        if wait == 0: self.io_send(op='resume'); emit(ev='ignored', text=text); return self.rest()  # чекати й так нема на що
        self.prompt(x, join(self.kept, text))

    def hush(self):
        """Людина взяла слово: решту відповіді не читаємо."""
        cut = self.silence()
        if cut is None: self.io_send(op='resume')
        self.kept_cut = cut or self.kept_cut; self.cut = self.busy

    def prompt(self, x, text, last=False):
        self.hush(); cut = self.kept_cut; self.kept_cut = None; self.keep(''); self.busy = True
        emit(ev='prompt', text=text, p=round(x['p'], 2), wait=x['ms'], asr=x.get('asr'), last=last, heard=cut[0] if cut else None, cut=cut[1] if cut else None)
        self.rest() if self.muted else self.set('thinking', text)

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
            elif op == 'tell':
                if not (e.get('auto') and self.quiet): self.tell(e['text'])
            elif op == 'named': self.named = e['on']; self.wake(); self.u is None and self.rest()
            elif op == 'hush': self.silence(); self.cut = self.busy; self.rest()
            elif op == 'mute':
                self.muted = e['on']
                if self.u and self.muted: self.late = self.u; self.skip = self.u['id']; self.io_send(op='flush', u=self.skip)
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

    def chime(self, called=False):
        """Дві м'які висхідні ноти: мікрофон уже слухає. Одна: почув своє ім'я."""
        import numpy as np
        out = np.zeros(int(.6 * 24000), 'float32')
        for hz, at in ((987.8, 0),) if called else ((659.3, 0), (987.8, .13)):
            x = np.arange(len(out) - int(at * 24000)) / 24000
            out[int(at * 24000):] += (.16 * np.sin(2 * np.pi * hz * x) * np.exp(-x * 9) * np.minimum(1, x / .008)).astype('float32')
        out[-480:] *= np.linspace(1, 0, 480, dtype='float32')
        self.io_send(op='play', id=0, pcm=base64.b64encode(out.tobytes()).decode())

    def check(self):
        if self.playing and len(self.done) >= len(self.sent):
            self.spoken = self.heard_now(); self.quiet_at = time.monotonic()
            self.playing = self.aside = False; self.sent = []; self.pars = []; self.done = set()
            if self.mine: self.wake()
            if self.u is None: self.rest()

    def loop(self):
        try:
            while True:
                try: self.handle(*self.inbox.get(timeout=1 if self.named else None))
                except queue.Empty: self.u is None and len(self.ready) == 3 and self.rest()  # чи не час заснути
        except (SystemExit, KeyboardInterrupt): pass
        finally: self.io.terminate(); emit(ev='closed'); os._exit(0)


if __name__ == '__main__':
    lock = open(os.path.join(HERE, '.lock'), 'w')
    if not TEST:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: emit(ev='fatal', message='Голос уже ввімкнено в іншій сесії.'); sys.exit(1)
    v = sys.argv[sys.argv.index('--voice') + 1] if '--voice' in sys.argv else '7'
    r = float(sys.argv[sys.argv.index('--rate') + 1]) if '--rate' in sys.argv else 1.0
    c = Conversation(by_number(v), '--named' in sys.argv, r if RATES[0] <= r <= RATES[-1] else 1.0); c.start(); c.loop()
