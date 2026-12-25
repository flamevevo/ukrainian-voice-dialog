export type Phase = 'off' | 'loading' | 'listening' | 'hearing' | 'thinking' | 'speaking' | 'muted'
export type View = { phase: Phase; text: string; problem: string; isQuiet: boolean }

declare module 'claude-code' {
  interface PluginState {
    'holos-voice': { view: Shaped<View> }
  }
}
