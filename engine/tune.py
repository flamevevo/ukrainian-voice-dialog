"""Автоналаштування під мікрофон і динаміки цього Mac. Близько чотирьох-п’яти хвилин, підказує голосом.

1. Мовчання: програма говорить сама і міряє, скільки її голосу повертається в мікрофон.
2. Голос людини: людина перебиває, програма міряє її рівень.
3. Вибір порогу між ними й перевірка на справжній розмові.
Звук не записується: з мікрофона беруться лише рівні та розпізнані слова.
"""
import argparse, base64, datetime, fcntl, json, os, signal, subprocess, sys, tempfile, threading, time, wave
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
TUNING = os.path.join(HERE, '..', 'tuning.json')
DEFAULT_GATE, DEFAULT_SETTLE, VOICE_P = -35.0, 2.0, .6
PHRASE = "Перевіряю зв'язок. Датчик руху краще поставити біля дверей, тоді світло вмикатиметься одразу."
CUT = 'Зачекай, у мене питання.'


def choose(echo, human):
    """echo: [(рівень, секунда від початку)], human: рівні людини за спробами. Повертає (поріг, вікно, пояснення) або (None, None, причина)."""
    if len(human) < 3: return None, None, 'замало спроб, у яких чути людину'
    human = sorted(human); low = human[len(human) // 5]
    levels = sorted(e[0] for e in echo); note = ''
    if len(levels) >= 4 and levels[-1] - levels[-2] > 8:
        echo = [e for e in echo if e[0] != levels[-1]]; note = f'один гучний звук ({levels[-1]:.0f} дБ) відкинуто як сторонній'; levels.pop()
    loud = levels[-1] if levels else None
    if loud is not None and low - loud < 6:
        return None, None, f'поки програма говорила, мікрофон чув звук {loud:.0f} дБ, майже як твій голос ({low:.0f} дБ). Якщо поруч ніхто не говорив, це луна: зменш гучність динаміків або візьми навушники'
    gate = min(max(DEFAULT_GATE, loud + 5) if levels else DEFAULT_GATE, low - 6)
    if levels: gate = max(gate, (loud + low) / 2 if low - loud < 11 else loud + 1)
    settle = min(4.0, max([DEFAULT_SETTLE] + [age + .5 for _, age in echo]))
    return round(max(-55.0, min(-15.0, gate)), 1), round(settle, 1), note


def odd_one(plays):
    """Номер єдиного прогону, набагато гучнішого за решту: так виглядає чужа розмова, а не луна. Інакше None."""
    top = [max((d for d, _ in p), default=-70.0) for p in plays]
    i = top.index(max(top)); rest = max(top[:i] + top[i + 1:])
    return i if top[i] > -38 and top[i] - rest > 8 else None


def human_level(chunks, floor):
    """Рівень людини в одній спробі: найгучніший із перших двох шматків голосу. None, якщо її не чути."""
    voice = [c['db'] for c in chunks if c['p'] >= VOICE_P]
    if not voice or max(voice) < floor + 6: return None
    near = [d for d in voice if d >= max(voice) - 15 and d > floor]
    return max(near[:2])


class Child:
    """Дочірній процес із JSON-рядками."""
    def __init__(self, args, **env):
        self.ev = []; self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1, env={**os.environ, **env})
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            try: self.ev.append(json.loads(line))
            except ValueError: pass

    def send(self, **o): self.p.stdin.write(json.dumps(o) + '\n')

    def until(self, f, seconds, start=0):
        end = time.time() + seconds
        while time.time() < end:
            for e in self.ev[start:]:
                if e['ev'] == 'fatal': raise SystemExit('Помилка: ' + e.get('message', ''))
                if f(e): return e
            if self.p.poll() is not None: raise SystemExit('Модуль звуку зупинився.')
            time.sleep(.03)

    def ready(self):
        if not self.until(lambda e: e['ev'] == 'ready', 90): raise SystemExit('Модуль звуку не запустився.')

    def close(self):
        if self.p.poll() is None: self.p.terminate()
        try: self.p.wait(5)
        except subprocess.TimeoutExpired: self.p.kill()


class Tuner:
    def __init__(self, a):
        import voice, numpy as np
        self.a = a; self.np = np; self.child = None; self.old = None
        self.say = lambda *t: print(*t, file=voice.OUT, flush=True)
        self.lock = open(os.path.join(HERE, '.lock'), 'w'); self.locked()
        self.say('Готую голос…'); self.sp = voice.Speaker(None, voice.by_number(a.voice)); self.sp.load(); self.cache = {}
        self.echo_args = ['--file', '1', '--echo', '-18'] if a.self_test else []

    def locked(self):
        try: fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError: raise SystemExit('Голосову розмову зараз увімкнено. Заверши її і запусти ще раз.')

    def pcm(self, text, voice=None):
        if (text, voice) not in self.cache:
            parts = [self.np.asarray(c, 'float32').ravel() for c in self.sp.m.stream(self.sp.phonemes(text), voice=voice or self.sp.voice)]
            self.cache[text, voice] = self.np.concatenate(parts)
        return self.cache[text, voice]

    def open(self):
        # Поріг 0 дБ і довге вікно: під час вимірювання ніщо не стає реплікою і не заважає звучанню.
        self.child = Child([os.path.join(HERE, '..', 'helper', '.build', 'release', 'VoiceIO'), '--levels', '1', '--gate', '0', '--settle', '600', *self.echo_args])
        self.child.ready(); time.sleep(1); self.n = 0

    def play(self, text, person=False):
        """Відтворює фразу і повертає рівні мікрофона, поки вона звучить."""
        self.n += 1; n, start, pcm = self.n, len(self.child.ev), self.pcm(text)
        self.child.send(op='play', id=n, pcm=base64.b64encode(pcm.tobytes()).decode())
        if person and self.a.self_test: time.sleep(.6); self.child.send(op='say_file', path=self.person)
        self.child.until(lambda e: e['ev'] == 'played' and e['id'] == n, len(pcm) / 24000 + 5, start)
        return [e for e in self.child.ev[start:] if e['ev'] == 'level' and e['age'] >= 0]

    def listen(self):
        got = [(c['db'], c['age']) for c in self.play(PHRASE) if c['p'] >= VOICE_P]
        self.say('  луна, схожа на голос:', f'{len(got)} разів, найгучніше {max(d for d, _ in got):.0f} дБ' if got else 'немає'); return got

    def measure(self):
        plays = []; human = []
        self.say('Крок 1 з 3. Помовч, поки програма говорить сама.')
        for launch in range(2):  # глушіння луни налаштовується заново з кожним запуском
            self.open()
            if launch == 0: self.play('Починаємо налаштування. Помовч, будь ласка, доки я не скажу говорити.')
            for gap in (1, 3, 6):
                time.sleep(gap); plays.append(self.listen())
            if launch == 0: self.child.close()
        i = odd_one(plays)
        if i is not None:
            self.say(f'  прогін {i + 1} значно гучніший за решту, переміряю'); self.child.close(); self.open()
            self.play('Я почула якийсь голос. Помовч, будь ласка, ще трохи, я переміряю.')
            again = []
            for gap in (1, 4, 4): time.sleep(gap); again.append(self.listen())
            if max((d for p in again for d, _ in p), default=-70.0) < max(d for d, _ in plays[i]) - 8:
                plays.pop(i); self.say('  не повторилося: це був сторонній звук, не враховую')
            plays += again
        echo = [e for p in plays for e in p]
        self.say(f'Крок 2 з 3. П\'ять разів перебий програму звичайним голосом: «{CUT}»')
        self.play("Тепер твоя черга. Щойно почуєш «перевіряю зв'язок», одразу скажи звичайним голосом: зачекай, у мене питання. І так п'ять разів.")
        floor = max((d for d, _ in echo), default=-60.0)
        for i in range(5):
            time.sleep(2.5); level = human_level(self.play(PHRASE, person=True), max(-60.0, floor)); time.sleep(.5)
            self.say(f'  спроба {i + 1}:', 'голосу не чути' if level is None else f'{level:.0f} дБ')
            if level is not None: human.append(level)
        self.play('Дякую. Зараз перевірю результат, зачекай кілька секунд.'); self.child.close()
        return echo, human

    def verify(self, gate, settle):
        """Справжня розмова з новим порогом. Повертає (хибні репліки, вдалі перебивання)."""
        self.say('Крок 3 з 3. Перевірка.')
        fcntl.flock(self.lock, fcntl.LOCK_UN)  # замок потрібен самій розмові
        args = ' '.join((['--echo', '-18'] if self.a.self_test else []) + ['--levels', '1', '--gate', str(gate), '--settle', str(settle)])
        c = self.child = Child([sys.executable, '-W', 'ignore', os.path.join(HERE, 'voice.py'), '--voice', self.a.voice] + (['--file', '1'] if self.a.self_test else []), VOICEIO_ARGS=args)
        c.ready(); time.sleep(1.5)

        def reply(text, person=False):
            start = len(c.ev); c.send(op='start'); c.send(op='say', text=text + ' '); c.send(op='done')
            c.until(lambda e: e['ev'] == 'state' and e['state'] == 'speaking', 8, start); spoke = len(c.ev)
            if person and self.a.self_test:
                c.until(lambda e: e['ev'] == 'level' and 0 <= e['age'] < 1, 8, start); time.sleep(.6); c.send(op='say_file', path=self.person)
            c.until(lambda e: e['ev'] == 'state' and e['state'] in ('listening', 'thinking'), 25, spoke); time.sleep(2.5)
            hit = any(e['ev'] in ('prompt', 'abort') for e in c.ev[start:]); c.send(op='hush'); c.send(op='done'); return hit

        reply('Знову помовч, будь ласка.'); wrong = 0
        for gap in (1, 5, 10, 1): time.sleep(gap); hit = reply(PHRASE); wrong += hit; self.say('  мовчання:', 'хибна репліка' if hit else 'чисто')
        reply('А тепер знову перебивай мене, чотири рази.'); good = 0
        for _ in range(4): time.sleep(1); hit = reply(PHRASE, person=True); good += hit; self.say('  перебивання:', 'почуто' if hit else 'не почуто')
        reply('Готово, дякую.'); c.close(); return wrong, good

    def run(self):
        if self.a.self_test: self.make_person()
        if self.a.volume is not None: self.old = volume(); volume(self.a.volume)
        echo, human = self.measure(); gate, settle, note = choose(echo, human)
        if gate is None: self.say(f'\nНе налаштовано: {note}. Попередні значення лишилися.'); return 1
        if note: self.say('  ' + note)
        self.say(f'Поріг {gate:.0f} дБ, вікно {settle:.1f} с (звичайні: {DEFAULT_GATE:.0f} дБ, {DEFAULT_SETTLE:.0f} с)')
        wrong, good = self.verify(gate, settle)
        self.say(f'\nХибних реплік: {wrong} з 4. Перебити вдалося: {good} з 4.')
        if wrong or good < 3: self.say('Не збережено: перевірка не пройшла. Запусти ще раз у тиші. Попередні значення лишилися.'); return 1
        if self.a.self_test: self.say('Самоперевірка пройшла, нічого не збережено.'); return 0
        data = dict(gate=gate, settle=settle, date=datetime.date.today().isoformat(), volume=volume(),
                    echo=[round(d) for d, _ in echo], human=[round(d) for d in human])
        with open(TUNING + '.new', 'w') as f: json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(TUNING + '.new', TUNING)
        self.say('Збережено. Діятиме з наступного запуску голосової розмови.'); return 0

    def make_person(self):
        import voice
        x = self.pcm(CUT, voice.by_number('5')); loud = x[abs(x) > .01]; x = x * 10 ** (-22 / 20) / self.np.sqrt((loud ** 2).mean())
        self.person = os.path.join(tempfile.mkdtemp(prefix='holos-tune-'), 'person.wav')
        with wave.open(self.person, 'w') as w:
            w.setparams((1, 2, 24000, 0, 'NONE', '')); w.writeframes((x.clip(-1, 1) * 32767).astype('<i2').tobytes())

    def close(self):
        if self.child: self.child.close()
        if self.old is not None: volume(self.old)
        if self.a.self_test and hasattr(self, 'person'): os.remove(self.person); os.rmdir(os.path.dirname(self.person))


def volume(to=None):
    """Гучність динаміків у відсотках. None, якщо пристрій нею не керує."""
    s = 'output volume of (get volume settings)' if to is None else f'set volume output volume {int(to)}'
    r = subprocess.run(['osascript', '-e', s], capture_output=True, text=True).stdout.strip()
    return int(r) if r.isdigit() else None


def main():
    p = argparse.ArgumentParser(prog='tune.sh', description='Підбирає поріг луни під мікрофон і динаміки цього Mac.')
    p.add_argument('--yes', action='store_true', help='почати без запитання (людина вже погодилася)')
    p.add_argument('--volume', type=int, choices=range(0, 101), metavar='0-100', help='гучність на час налаштування, потім повернеться попередня')
    p.add_argument('--voice', default='7', help='номер голосу')
    p.add_argument('--show', action='store_true', help='показати збережені значення'); p.add_argument('--reset', action='store_true', help='повернути звичайні значення')
    p.add_argument('--self-test', action='store_true', help='перевірити сам скрипт без мікрофона й динаміків'); a = p.parse_args()
    if a.show: print(open(TUNING).read() if os.path.exists(TUNING) else f'Діють звичайні значення: {DEFAULT_GATE:.0f} дБ, {DEFAULT_SETTLE:.0f} с.'); return 0
    if a.reset:
        if os.path.exists(TUNING): os.remove(TUNING)
        print('Діють звичайні значення.'); return 0
    if not (a.yes or a.self_test):
        print('Налаштування триває близько чотирьох хвилин, увімкне мікрофон і говоритиме через динаміки.\nПостав звичну гучність, сядь у тиші та слухай підказки. Звук не записується.')
        try: input('Enter – почати, Ctrl+C – вийти. ')
        except (EOFError, KeyboardInterrupt): print('\nНе розпочато.'); return 1
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1)); t = Tuner(a)
    try: return t.run()
    except KeyboardInterrupt: t.say('\nЗупинено. Попередні значення лишилися.'); return 1
    finally: t.close()


if __name__ == '__main__': sys.exit(main())
