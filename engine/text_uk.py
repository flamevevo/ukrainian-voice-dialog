"""Готує текст Claude до озвучення: прибирає розмітку, читає числа й латиницю."""
import re
from num2words import num2words

WORDS = {
    'claude': 'Клод', 'code': 'код', 'mac': 'мак', 'macos': 'мак о-ес', 'github': 'гітхаб', 'git': 'гіт', 'python': 'пайтон',
    'swift': 'свіфт', 'javascript': 'джаваскрипт', 'typescript': 'тайпскрипт', 'google': 'гугл', 'apple': 'епл', 'iphone': 'айфон',
    'home': 'хоум', 'assistant': 'асистент', 'wifi': 'вайфай', 'wi-fi': 'вайфай', 'bluetooth': 'блютуз', 'desktop': 'десктоп',
    'ok': 'окей', 'email': 'імейл', 'online': 'онлайн', 'windows': 'віндовс', 'linux': 'лінукс', 'docker': 'докер', 'chrome': 'хром',
    'part-db': 'парт-дібі', 'esphome': 'і-ес-пі-хоум', 'json': 'джейсон', 'readme': 'рідмі', 'hugging': 'хагінг', 'face': 'фейс',
    'arduino': 'ардуїно', 'fusion': 'ф\'южн', 'blender': 'блендер', 'anthropic': 'антропік', 'opus': 'опус', 'sonnet': 'сонет',
}
LETTERS = dict(zip('abcdefghijklmnopqrstuvwxyz', 'ей бі сі ді і еф джі ейч ай джей кей ел ем ен о пі к\'ю ар ес ті ю ві дабл-ю екс вай зет'.split()))
TRANSLIT = [('sch', 'ш'), ('tion', 'шн'), ('sh', 'ш'), ('ch', 'ч'), ('th', 'т'), ('ph', 'ф'), ('ck', 'к'), ('ee', 'і'), ('oo', 'у'), ('ou', 'ау'), ('ea', 'і'), ('qu', 'кв'), ('ay', 'ей'), ('ai', 'ей')]
SINGLE = dict(zip('abcdefghijklmnopqrstuvwxyz', 'а б к д е ф г х і дж к л м н о п к р с т а в в кс і з'.split()))
UNITS = {'%': 'відсотків', '°C': 'градусів', '₴': 'гривень', 'грн': 'гривень', '$': 'доларів', '€': 'євро', 'ГБ': 'гігабайтів', 'МБ': 'мегабайтів', 'КБ': 'кілобайтів',
         'км': 'кілометрів', 'кг': 'кілограмів', 'мм': 'міліметрів', 'см': 'сантиметрів', 'мс': 'мілісекунд', 'В': 'вольт', 'Вт': 'ват', 'мА': 'міліампер', 'Ом': 'ом', 'Гц': 'герц', 'кОм': 'кілоом'}


def latin(m):
    w = m.group(0); low = w.lower()
    if low in WORDS: return WORDS[low]
    if (w.isupper() and len(w) <= 5) or len(w) == 1: return '-'.join(LETTERS[c] for c in low if c in LETTERS)
    if low.endswith('e') and len(low) > 3: low = low[:-1]
    for a, b in TRANSLIT: low = low.replace(a, b)
    return ''.join(SINGLE.get(c, c) for c in low)


def number(m):
    s = m.group(0).replace('\u00a0', '').replace(' ', '').replace(',', '.')
    try: return num2words(float(s) if '.' in s else int(s), lang='uk')
    except Exception: return m.group(0)


def speakable(t):
    t = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', t)
    t = re.sub(r'https?://\S+', 'посилання', t)
    t = re.sub(r'`([^`]*)`', r'\1', t)
    t = re.sub(r'^\s*(#{1,6}\s+|>\s*|[-*+•]\s+|\d+[.)]\s+)', '', t)
    t = re.sub(r'\*\*|__|~~|(?<!\w)[*_]|[*_](?!\w)', '', t)
    t = re.sub(r'[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]', '', t)
    t = t.replace('’', "'").replace('ʼ', "'").replace('№', ' номер ').replace('&', ' і ').replace('→', ', ').replace('≈', ' приблизно ').replace('~', ' приблизно ')
    t = re.sub(r'(\d)\s*[–-]\s*(\d)', r'\1 – \2', t)
    t = re.sub(r'(\d{1,2}):(\d{2})\b', r'\1 \2', t)
    t = re.sub(r'([$€₴])\s?(\d+(?:[.,]\d+)?)', r'\2 \1', t)
    t = re.sub(r'(?<![\w)])[-−](?=\d)', 'мінус ', t)
    t = re.sub(r'(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])', ' ', t)
    t = re.sub(r'(?<=\w)\.(?=[A-Za-z])', ' крапка ', t)
    for u, w in sorted(UNITS.items(), key=lambda x: -len(x[0])):
        t = re.sub(r'(?<=\d)\s?' + re.escape(u) + r'(?!\w)', ' ' + w, t)
    t = re.sub(r'\d{1,3}(?:[ \u00a0]\d{3})+(?!\d)|\d+(?:[.,]\d+)?', number, t)
    t = re.sub(r"[A-Za-z]+(?:-[A-Za-z]+)*", lambda m: latin(m) if m.group(0).lower() in WORDS or '-' not in m.group(0) else re.sub('[A-Za-z]+', latin, m.group(0)), t)
    t = re.sub(r'[/\\|_=<>{}\[\]#^@+]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t if re.search(r'\w', t) else ''


class Sentences:
    """Нарізає потік тексту на речення з номером думки (абзацу), пропускає код і таблиці."""
    END = re.compile(r'[.!?…]+["»)\*]*(?=\s)|\n+')

    def __init__(self): self.buf = ''; self.code = False; self.first = True; self.par = 0

    def push(self, delta, final=False):
        self.buf += delta; out = []
        while self.buf:
            if self.code:
                i = self.buf.find('```')
                if i < 0:
                    self.buf = '' if final else self.buf[-2:]
                    break
                self.buf = self.buf[i + 3:]; self.code = False; continue
            fence = self.buf.find('```'); m = self.END.search(self.buf)
            if fence >= 0 and (not m or fence < m.end()):
                self._add(out, self.buf[:fence]); self.buf = self.buf[fence + 3:]; self.code = True; self.par += 1; continue
            if m:
                self._add(out, self.buf[:m.end()]); self.par += '\n' in m.group(); self.buf = self.buf[m.end():]; continue
            # Перше речення довге: починаємо говорити з першої частини.
            c = re.search(r'^.{45,}?[,;:–—](?=\s)', self.buf, re.S) if self.first else None
            if c: self._add(out, c.group(0)); self.buf = self.buf[c.end():]; continue
            break
        if final and not self.code: self._add(out, self.buf)
        if final: self.buf = ''; self.code = False; self.first = True; self.par += 1
        return out

    def _add(self, out, s):
        if s.lstrip().startswith('|'): return
        s = speakable(s)
        if s: out.append((self.par, s)); self.first = False
