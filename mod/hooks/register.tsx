import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Phase, View } from '../types'

const ROOT = '__HOLOS_VOICE_ROOT__'
const DEFAULT_VOICE = '7'
const VOICES = ['7', '5']
/** Довші нотатки – це вже міркування, їх не читаємо. */
const NOTE_MAX = 400

/**
 * Чи звернена нотатка до людини. Службові міркування приходять тим самим каналом, але англійською,
 * тож читаємо лише українські. Кілька латинських назв («Запускаю docker compose») не заважають.
 */
const isForPerson = (note: string) => {
  const cyrillic = (note.match(/[а-яіїєґ]/gi) ?? []).length
  const latin = (note.match(/[a-z]/gi) ?? []).length
  return cyrillic > latin || (/^[^a-zа-яіїєґ]*[а-яіїєґ]/i.test(note) && cyrillic * 3 >= latin)
}

const OFF: View = { phase: 'off', text: '', problem: '', isQuiet: false, isNamed: false }
const view = atom({ plugin: 'holos-voice', key: 'view' } as const, OFF, { shape: 'view-3' })

const LABEL: Record<Phase, string> = {
  off: '',
  loading: 'Готую голос…',
  asleep: '😴 Сплю, скажіть «Клоде»',
  listening: '🎙 Слухаю',
  hearing: '🎙 Чую вас',
  waiting: '✋ Чекаю на продовження',
  thinking: '💭 Думаю',
  speaking: '🔊 Говорю',
  muted: '🔇 Мікрофон вимкнено',
}

type Step = { content: string; status: string }

/** Скільки триває робота, словами: цифри голос прочитав би не в тому роді. */
const spent = (ms: number) => {
  const n = Math.round(ms / 60_000)
  if (n < 1) return 'менше хвилини'
  if (n === 1) return 'хвилину'
  if (n === 2) return 'дві хвилини'
  if (n < 5) return `${n} хвилини`
  if (n >= 60) return 'понад годину'
  return `${n <= 20 ? n : Math.round(n / 5) * 5} хвилин`
}

const left = (n: number) =>
  n === 0 ? 'Це останній крок.' : `Після цього ще ${n} ${n === 1 ? 'крок' : n < 5 ? 'кроки' : 'кроків'}.`

/** Чим зайнятий інструмент: його опис, якщо він українською, інакше загальні слова. */
const busyWith = (tool: string, input: Record<string, unknown>) => {
  const about = typeof input.description === 'string' ? input.description.trim() : ''
  if (about !== '' && about.length <= 120 && isForPerson(about)) return about
  if (tool === 'Bash') return 'виконую команду'
  if (['Read', 'Grep', 'Glob'].includes(tool)) return 'читаю файли'
  if (['Edit', 'Write', 'NotebookEdit'].includes(tool)) return 'змінюю файли'
  if (['WebSearch', 'WebFetch'].includes(tool)) return 'шукаю в інтернеті'
  if (tool === 'Agent' || tool === 'Task') return 'чекаю на помічника'
  return 'працюю з інструментами'
}

/** План, який Claude веде під час роботи; форма залежить від інструмента. */
const planAfter = (plan: Step[], tool: string, input: Record<string, unknown>): Step[] => {
  const list = tool === 'TodoWrite' ? input.todos : tool.endsWith('update_plan') ? input.items : undefined
  if (Array.isArray(list)) return list.map(i => ({ content: String(i?.content ?? ''), status: String(i?.status ?? '') }))
  if (!tool.endsWith('update_plan')) return plan
  const next = plan.map(i => ({ ...i }))
  if (input.advance === true) {
    for (const i of next) if (i.status === 'in_progress') i.status = 'completed'
    const step = next.find(i => i.status === 'pending')
    if (step) step.status = 'in_progress'
  }
  if (Array.isArray(input.done)) for (const n of input.done) if (next[Number(n) - 1]) next[Number(n) - 1]!.status = 'completed'
  const step = next[Number(input.start) - 1]
  if (step) step.status = 'in_progress'
  return next
}

const GUIDE = `The person is talking with you by voice: this prompt was transcribed by local speech recognition, and your visible text is read aloud in Ukrainian as you write it.
- Reply in Ukrainian, the way people speak: short, natural sentences, usually one to four. Put the answer first. Go longer only when asked.
- No headings, tables, lists, emoji or markdown in what should be heard. Code, commands and long links go in fenced code blocks: these are shown on screen and never read aloud, so say in words what is there.
- Write numbers, units, dates and abbreviations as Ukrainian words in the right grammatical case, and foreign names in Cyrillic as they sound.
- Before work that takes time, say in one short sentence what you are about to do. Do not narrate every step.
- Words may be misheard. Read for the intent, and ask briefly when the meaning is unclear. Confirm by voice before anything destructive or hard to undo.
- The person can interrupt you at any moment. When they do, answer what they just said and do not repeat what they already heard.`

type Child = Awaited<ReturnType<EngineInterface['process']['open']>>['token']
type FromEngine = {
  ev: string
  state?: Phase
  text?: string
  message?: string
  heard?: string | null
  cut?: string | null
  /** Репліка скінчилася словами «заверши розмову». */
  last?: boolean
  on?: boolean
  rate?: number
}

/** Виклики, які живуть довше за один хук; їх створює session.start. */
type Api = {
  open: () => Promise<Child>
  send: (token: Child, text: string) => Promise<void>
  read: (token: Child) => ReturnType<EngineInterface['process']['read']>
  close: (token: Child) => Promise<void>
  submit: (text: string, isSteering: boolean) => Promise<unknown>
  /** Рядок, який читає модель, а людина не бачить. */
  note: (text: string) => Promise<unknown>
  abort: (turnId: string) => Promise<void>
  /** Дописати в поле вводу, нічого не надсилаючи. */
  draft: (text: string) => Promise<unknown>
  show: (change: Partial<View>) => Promise<unknown>
  save: (key: 'named' | 'rate', value: boolean | number) => Promise<unknown>
  isNamed: () => Promise<boolean>
  now: () => Promise<number>
  sleep: (ms: number) => Promise<void>
  lastReply: () => Promise<string>
  log: (text: string) => void
}

export const register: Register = on => {
  let api: Api | undefined
  let child: Child | undefined
  let turnId: string | undefined
  let tools = 0
  let isStarting = false
  /** Останнє, що написав Claude: його читає повтор. */
  let lastReply = ''
  let prompts = 0
  /** Притримане словом «чекай»: ще не надіслане. */
  let kept = ''
  /** Чим зайнята поточна робота: для «що там?». */
  let plan: Step[] = []
  let doing = ''
  let startedAt = 0
  let last: { tool: string; input: Record<string, unknown> } | undefined
  /** Чого програма чекає від людини; номер відрізняє новий запит від старого. */
  let waitingFor = ''
  let waits = 0

  const send = (message: Record<string, unknown>) => {
    if (api && child) void api.send(child, JSON.stringify(message) + '\n').catch(() => {})
  }
  const show = async (change: Partial<View>) => void (await api?.show(change))

  const stopTurn = async () => {
    if (api && turnId) await api.abort(turnId).catch(() => {})
  }

  const submit = async (e: FromEngine) => {
    if (!api || !e.text) return
    const context = prompts % 12 === 0 ? [GUIDE] : ['Voice conversation: reply in short spoken Ukrainian, no markdown.']
    prompts += 1
    if (e.cut) {
      context.push(
        `The person interrupted your spoken reply. They heard: "${e.heard || '(only its beginning)'}". They cut you off during: "${e.cut}". The rest was not heard.`,
      )
    }
    if (e.last) context.push('The person has just ended the voice conversation: this reply will be read on the screen, not heard.')
    await api.note(context.join('\n\n')).catch(error => api?.log(String(error)))
    // Робота з інструментами триває: репліка доповнює її, а не скасовує.
    if (turnId && tools > 0) {
      void api.submit(e.text, true).catch(() => {})
      send({ op: 'start' })
      return
    }
    await stopTurn()
    void api.submit(e.text, false).catch(() => {})
  }

  const repeat = async () => {
    if (lastReply === '') lastReply = (await api?.lastReply().catch(() => '')) ?? ''
    send({ op: 'repeat', text: lastReply })
  }

  const report = async () => {
    const now = (await api?.now()) ?? 0
    const step = plan.find(i => i.status === 'in_progress')
    const text = !turnId
      ? 'Зараз нічого не роблю.'
      : waitingFor !== ''
        ? 'Чекаю на тебе: потрібна відповідь на екрані.'
        : [
            `Працюю вже ${spent(now - startedAt)}.`,
            step && isForPerson(step.content) ? `Зараз: ${step.content}.` : doing !== '' ? `Зараз ${doing}.` : 'Зараз думаю.',
            step ? left(plan.filter(i => i.status === 'pending').length) : '',
          ].filter(part => part !== '').join(' ')
    send({ op: 'tell', text })
  }

  /** Робота стала й чекає на людину: кажемо про це вголос. Відповідають лише на екрані. */
  const announce = async (kind: string) => {
    waits += 1
    waitingFor = kind
    const mine = waits
    if (kind === '' || !child) return
    await api?.sleep(1500)
    if (mine !== waits) return
    const questions = last?.tool === 'AskUserQuestion' ? last.input.questions : undefined
    const question = Array.isArray(questions) ? String(questions[0]?.question ?? '') : ''
    const about = typeof last?.input.description === 'string' && isForPerson(last.input.description) ? last.input.description : ''
    const text =
      question !== ''
        ? `Маю питання. ${isForPerson(question) ? question : ''} Відповідь обери на екрані.`
        : kind === 'permission prompt' || kind === 'sandbox request'
          ? `Потрібен твій дозвіл${about === '' ? '' : `: ${about}`}. Подивись на екран.`
          : 'Потрібна твоя відповідь на екрані.'
    send({ op: 'tell', text, auto: true })
  }

  const setNamed = async (isNamed: boolean) => {
    await api?.save('named', isNamed)
    await show({ isNamed })
  }

  const setSound = async (isOn: boolean) => {
    send({ op: 'sound', on: isOn })
    await show({ isQuiet: !isOn })
  }

  const hear = async (e: FromEngine) => {
    if (e.ev === 'state' && e.state) await show({ phase: e.state, text: e.text ?? '' })
    else if (e.ev === 'prompt') await submit(e)
    else if (e.ev === 'kept') kept = e.text ?? ''
    else if (e.ev === 'repeat') await repeat()
    else if (e.ev === 'status') await report()
    else if (e.ev === 'named') await setNamed(e.on === true)
    else if (e.ev === 'rate') await api?.save('rate', e.rate ?? 1)
    else if (e.ev === 'abort') await stopTurn()
    else if (e.ev === 'quit') await stop()
    else if (e.ev === 'fatal') await stop(e.message ?? 'Голосовий модуль зупинився.')
    else if (e.ev === 'log') api?.log(e.message ?? '')
  }

  const listen = async (io: Api, token: Child) => {
    let rest = ''
    try {
      for (;;) {
        const piece = await io.read(token)
        if ('exit' in piece) break
        if (piece.stream !== 'stdout' || !('text' in piece)) continue
        const lines = (rest + piece.text).split('\n')
        rest = lines.pop() ?? ''
        for (const line of lines) {
          if (line.trim() && child === token) await hear(JSON.parse(line) as FromEngine)
        }
      }
    } catch (error) {
      io.log(String(error))
    }
    if (child === token) await stop('Голосовий модуль зупинився.')
  }

  const start = async () => {
    if (!api || child || isStarting) return
    isStarting = true
    prompts = 0
    try {
      await show({ phase: 'loading', text: '', problem: '', isNamed: await api.isNamed() })
      const token = await api.open()
      child = token
      if (turnId) send({ op: 'start' })
      void listen(api, token)
    } catch (error) {
      await stop(`Не вдалося запустити голос: ${String(error)}`)
    } finally {
      isStarting = false
    }
  }

  const stop = async (problem = '') => {
    const token = child
    child = undefined
    const unsent = kept
    kept = ''
    if (api && token) await api.close(token).catch(() => {})
    if (api && unsent !== '') await api.draft(unsent).catch(error => api?.log(String(error)))
    await show({ ...OFF, problem })
  }

  on('session.start', async ($, e, next) => {
    api = {
      open: async () => {
        const voice = String((await $.store.get('voice')) ?? DEFAULT_VOICE)
        const rate = String(Number(await $.store.get('rate')) || 1)
        const isNamed = (await $.store.get('named')) === true
        const { token } = await $.process.open({
          argv: [`${ROOT}/voice-env/bin/python`, '-W', 'ignore', `${ROOT}/engine/voice.py`, '--voice', voice, '--rate', rate, ...(isNamed ? ['--named'] : [])],
          cwd: ROOT,
        })
        return token
      },
      send: (token, text) => $.process.send({ token, text }),
      read: token => $.process.read({ token }),
      close: token => $.process.close({ token }),
      submit: (text, isSteering) =>
        $.prompt.submit(isSteering ? { text, asUser: true, wait: false } : { text, asUser: true }),
      note: text => $.session.append({ message: { type: 'user', content: [{ type: 'text', text }] } }),
      abort: id => $.turn.abort({ turnId: id }),
      draft: async text => {
        const box = await $.prompt.read()
        return $.prompt.fill({ text: box.text.trim() === '' ? text : ` ${text}`, mode: 'append' })
      },
      show: change => update($, view, now => ({ ...now, ...change })),
      save: (key, value) => $.store.set(key, value),
      isNamed: async () => (await $.store.get('named')) === true,
      now: () => $.clock.now(),
      sleep: ms => $.clock.sleep(ms),
      lastReply: async () => {
        const rows = await $.session.messages()
        return rows.filter(row => row.role === 'assistant' && row.text.trim() !== '').at(-1)?.text ?? ''
      },
      log: text => void $.ui.log(`holos-voice: ${text}`, { to: 'debug' }),
    }
    await update($, view, () => OFF)
    await $.command.register({
      name: 'golos',
      description: 'Голосова розмова: увімкнути або вимкнути; /golos 7 чи /golos 5 – вибрати голос',
    })
    return next(e)
  })

  on('session.end', async ($, e, next) => {
    await stop()
    return next(e)
  })

  on('command.run', { command: 'golos' }, async ($, e) => {
    const pick = String(e.args ?? '').trim()
    if (VOICES.includes(pick)) {
      await $.store.set('voice', pick)
      send({ op: 'voice', name: pick })
      return { text: `Вибрано голос ${pick}.` }
    }
    if (child) {
      await stop()
      return { text: 'Голосову розмову завершено.' }
    }
    void start()
    return { text: 'Вмикаю голосову розмову.' }
  })

  on('session.state', ($, e, next) => {
    const kind = e.status === 'waiting' ? (e.waitingFor ?? 'input needed') : ''
    if (kind !== waitingFor) void announce(kind).catch(error => api?.log(String(error)))
    return next(e)
  })

  on('turn.start', ($, e, next) => {
    if (e.agentId === undefined) {
      plan = []
      doing = ''
      void $.clock.now().then(ms => { startedAt = ms })
      turnId = e.turnId
      tools = 0
      send({ op: 'start' })
    }
    return next(e)
  })

  on('turn.step', async function* ($, e, next) {
    if (e.agentId !== undefined) return yield* next(e)
    // Пам'ятаємо відповідь і без увімкненого голосу, щоб її можна було прочитати потім.
    let written = ''
    const stream = next(e)
    // Коротку репліку перед інструментом програма може віддати як видиму нотатку (thinking), а не як text.
    let note = ''
    let noteIndex = -1
    let hasText = false
    let isFlushed = false
    for await (const chunk of stream) {
      if (chunk.kind === 'text') {
        hasText = true
        isFlushed = false
        written += chunk.text
        lastReply = written
        send({ op: 'say', text: chunk.text })
      } else if (chunk.kind === 'thinking') {
        if (chunk.index !== noteIndex) note = ''
        noteIndex = chunk.index
        note += chunk.text
      } else if (chunk.kind === 'tool' && !isFlushed) {
        // Не чекаємо, доки допишуться аргументи: договорюємо одразу.
        isFlushed = true
        const said = note.trim()
        if (!hasText && said.length <= NOTE_MAX && isForPerson(said)) {
          lastReply = said
          send({ op: 'say', text: said })
        }
        send({ op: 'end' })
      }
      yield chunk
    }
    if (!isFlushed) send({ op: 'end' })
    return await stream.result
  })

  on('tool.call', async ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    tools += 1
    const input = e as unknown as Record<string, unknown>
    last = { tool: e.tool, input }
    plan = planAfter(plan, e.tool, input)
    if (!e.tool.endsWith('update_plan') && e.tool !== 'TodoWrite') doing = busyWith(e.tool, input)
    try {
      return await next(e)
    } finally {
      tools = Math.max(0, tools - 1)
    }
  })

  on('turn.complete', ($, e, next) => {
    if (e.agentId === undefined && e.turnId === turnId) {
      turnId = undefined
      tools = 0
      send({ op: 'done' })
    }
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)
    const { Box, Button, Text } = $.ui.resolve(e)
    const now = await read($, view)

    if (now.phase === 'off') {
      return (
        <Box gap="sm" justifyContent="space-between">
          <Text dimColor>{now.problem}</Text>
          <Button key="start" label="🎙 Голосова розмова" onPress={() => void start()} />
        </Box>
      )
    }
    const said = now.text.length > 90 ? `…${now.text.slice(-90)}` : now.text
    const isMuted = now.phase === 'muted'

    return (
      <Box gap="sm" justifyContent="space-between">
        <Box gap="sm">
          <Text>{LABEL[now.phase]}</Text>
          {now.isQuiet && <Text dimColor>звук вимкнено</Text>}
          {said !== '' && <Text dimColor>{said}</Text>}
        </Box>
        <Box gap="sm" flexWrap="wrap">
          {now.phase === 'speaking' && <Button key="hush" label="Замовкни" onPress={() => send({ op: 'hush' })} />}
          {now.phase !== 'loading' && <Button key="repeat" label="Повтори" onPress={() => repeat()} />}
          {now.phase !== 'loading' && (
            <Button
              key="named"
              label={now.isNamed ? 'Слухати завжди' : "На ім'я"}
              onPress={async () => {
                send({ op: 'named', on: !now.isNamed })
                await setNamed(!now.isNamed)
              }}
            />
          )}
          {now.phase !== 'loading' && (
            <Button
              key="sound"
              label={now.isQuiet ? 'Увімкнути звук' : 'Вимкнути звук'}
              onPress={() => setSound(now.isQuiet)}
            />
          )}
          {now.phase !== 'loading' && (
            <Button
              key="mute"
              label={isMuted ? 'Увімкнути мікрофон' : 'Вимкнути мікрофон'}
              onPress={() => send({ op: 'mute', on: !isMuted })}
            />
          )}
          <Button key="stop" label="Завершити" onPress={() => stop()} />
        </Box>
      </Box>
    )
  })
}
