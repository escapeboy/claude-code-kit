import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

import { type Export, line, merge, note, parse, rollup, table } from './register'

const r = (usd: number, turns = 1) => ({ turns, input: 1000, output: 500, cacheRead: 200_000, cacheWrite: 10_000, usd })

test('merge and rollup', async () => {
  const a = { '2026-10-08|~/src/a|claude-opus-5-5': r(2), '2026-10-07|~/src/b|claude-sonnet-5-5': r(1) }
  const b = { '2026-10-08|~/src/a|claude-opus-5-5': r(3), '2026-10-08|~/src/b|claude-sonnet-5-5': r(0.5) }
  const m = merge([a, b])
  expect(m['2026-10-08|~/src/a|claude-opus-5-5']!.usd).toBe(5)
  expect(rollup(m, 1).map(([p, x]) => [p, x.usd])).toEqual([['~/src/a', 5], ['~/src/b', 1.5]])
  expect(rollup(m, 1, '2026-10-08').map(([p, x]) => [p, x.usd])).toEqual([['~/src/a', 5], ['~/src/b', 0.5]])
  expect(rollup(m, 2)[0]![0]).toBe('claude-opus-5-5')
})

test('table and note', async () => {
  const t = table([['~/src/a', r(2.5, 3)]], 'проект')
  expect(t).toContain('| ~/src/a | 2.50 | 3 | 1K | 1K | 200K | 10K |')
  expect(t).toContain('**2.50**')
  const n = note('2026-10', [{ host: 'laptop', month: '2026-10', updated: 'x', agg: { '2026-10-08|~/a|m': r(1) } }, { host: 'buildbox', month: '2026-10', updated: 'y', agg: {} }])
  expect(n).toContain('## laptop')
  expect(n).toContain('## buildbox')
  expect(n).toContain('title: Claude разход 2026-10')
})

test('parse skips a line cut short', async () => {
  const good = line('2026-12-18|~/a|m', r(1))
  expect(parse(good + '["2026-12-18|~/a|m",{"tur\n' + good).length).toBe(2)
  expect(merge(parse(good + good))['2026-12-18|~/a|m']!.usd).toBe(2)
})

const HOME = '/home/me'
const DIR = `${HOME}/.claude/spend-ledger`
const NOW = Date.UTC(2026, 11, 18, 10)

const world = (on: On, files: Map<string, string>, mtime: Map<string, number>) => {
  const calls = { read: 0, write: 0, storeGet: 0 }
  const usd = { v: 0 }
  mock.env(on, { HOME })
  mock.clock(on, { now: NOW })
  on('store.get', async () => { calls.storeGet++; return { value: undefined } })
  on('session.usage', async () => ({ value: { startedAt: 0, context: { window: 1_000_000 }, rateLimits: [], cost: { usd: usd.v } } }))
  on('session.cwd', async () => ({ value: `${HOME}/src/a` }))
  on('turn.complete', async (_$, e) => ({ text: e.answer }))
  on('process.run', async (_$, e) => {
    const [, , , , dir, name] = e.argv
    const path = `${dir}/${name}`
    files.set(path, (files.get(path) ?? '') + String(e.init?.stdin ?? ''))
    return { value: { exitCode: 0, stdout: '', stderr: '' } as never }
  })
  on('fs.list', async (_$, e) => ({ value: [...files.keys()].filter(f => f.startsWith(`${e.path}/`)).map(f => ({ name: f.slice(String(e.path).length + 1), kind: 'file', size: 1, mtimeMs: 0, isLink: false })) as never }))
  on('fs.read', async (_$, e) => { calls.read++; return { value: files.get(e.path)! as never } })
  on('fs.stat', async (_$, e) => {
    if (!mtime.has(e.path)) throw new Error('ENOENT')
    return { value: { kind: 'file', size: 1, mtimeMs: mtime.get(e.path)!, isLink: false } as never }
  })
  on('fs.write', async (_$, e) => { calls.write++; files.set(e.path, e.text); mtime.set(e.path, NOW); return { value: undefined as never } })
  return { calls, usd }
}

const turn = (agentId?: string) => ({ agentId, answer: 'ok', durationMs: 1, isAborted: false, turnId: 't', reason: 'end_turn', category: null, explanation: null, usage: { input_tokens: 10, output_tokens: 5, cache_read_input_tokens: 0, cache_creation_input_tokens: 0, model: 'claude-haiku-5-5' } }) as never

test('a turn costs the same with thousands of sessions before it', async ($, on) => {
  const old = Array.from({ length: 10_000 }, () => line('2026-12-17|~/h|claude-haiku-5-5', r(0.5))).join('')
  const files = new Map([[`${DIR}/log/2026-12-17.jsonl`, old], [`${DIR}/log/2026-12-legacy.jsonl`, line('2026-12-01|~/h|claude-haiku-5-5', r(7))], [`${DIR}/log/2026-11-30.jsonl`, line('2026-11-30|~/h|m', r(99))]])
  const w = world(on, files, new Map())
  w.usd.v = 1.5
  await $.turn.complete(turn())
  const out = JSON.parse(files.get(`${DIR}/2026-12.json`)!) as Export
  expect(rollup(out.agg, 1).map(([p, x]) => [p, x.usd, x.turns])).toEqual([['~/h', 5007, 10_001], ['~/src/a', 1.5, 1]])
  expect(w.calls).toEqual({ read: 3, write: 1, storeGet: 0 })

  w.usd.v = 2
  await $.turn.complete(turn())
  await $.turn.complete(turn('agent-1'))
  expect(w.calls).toEqual({ read: 3, write: 1, storeGet: 0 })
  expect(merge(parse(files.get(`${DIR}/log/2026-12-18.jsonl`)!))['2026-12-18|~/src/a|claude-haiku-5-5']).toEqual({ turns: 2, input: 20, output: 10, cacheRead: 0, cacheWrite: 0, usd: 2 })
})
