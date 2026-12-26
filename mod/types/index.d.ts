export type Phase = 'off' | 'loading' | 'asleep' | 'listening' | 'hearing' | 'waiting' | 'thinking' | 'speaking' | 'muted'
export type View = { phase: Phase; text: string; problem: string; isQuiet: boolean; isNamed: boolean }

declare module 'claude-code' {
  interface PluginState {
    'holos-voice': { view: Shaped<View> }
  }
}
