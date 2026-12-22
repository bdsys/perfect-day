/**
 * @jest-environment node
 */
import { SpanKind, SpanStatusCode, type SpanContext } from '@opentelemetry/api'
import { resourceFromAttributes } from '@opentelemetry/resources'
import type { ReadableSpan, SpanExporter } from '@opentelemetry/sdk-trace-base'
import { ALLOWED_SPAN_ATTRIBUTES, ScrubbingExporter, scrubSpanName } from '@/lib/telemetryScrub'
import { otelConfig } from '@/lib/telemetryConfig'

const CTX: SpanContext = { traceId: 'a'.repeat(32), spanId: 'b'.repeat(16), traceFlags: 1 }

function span(over: Partial<Record<keyof ReadableSpan, unknown>> = {}): ReadableSpan {
  return {
    name: 'GET /p/[token]',
    kind: SpanKind.SERVER,
    spanContext: () => CTX,
    parentSpanContext: undefined,
    startTime: [1, 0],
    endTime: [2, 0],
    status: { code: SpanStatusCode.ERROR, message: 'boom for ada@example.com' },
    attributes: {},
    links: [],
    events: [],
    duration: [1, 0],
    ended: true,
    resource: resourceFromAttributes({
      'service.name': 'web',
      'service.version': 'abc1234',
      'deployment.environment': 'production',
      'telemetry.sdk.language': 'nodejs',
      'process.command_args': ['node', '--secret'],
      'vercel.host': 'example.com',
      'host.name': 'nuc',
    }),
    instrumentationScope: { name: 'next.js' },
    droppedAttributesCount: 0,
    droppedEventsCount: 0,
    droppedLinksCount: 0,
    ...over,
  } as ReadableSpan
}

function exportOne(s: ReadableSpan): { sent: ReadableSpan; inner: jest.Mocked<SpanExporter> } {
  const inner: jest.Mocked<SpanExporter> = {
    export: jest.fn((_spans, cb) => cb({ code: 0 })),
    shutdown: jest.fn(() => Promise.resolve()),
    forceFlush: jest.fn(() => Promise.resolve()),
  }
  new ScrubbingExporter(inner).export([s], () => {})
  return { sent: inner.export.mock.calls[0][0][0], inner }
}

describe('scrubSpanName', () => {
  it('scrubs secret paths in span names', () => {
    expect(scrubSpanName('GET /p/S3CRET')).toBe('GET /p/{token}')
    expect(scrubSpanName('render route (app) /p/[token]')).toBe('render route (app) /p/[token]')
  })

  it.each([
    ['GET /s/abc', 'GET /s/{token}'],
    ['GET /invite/abc', 'GET /invite/{token}'],
    ['GET /confirm/abc', 'GET /confirm/{token}'],
    ['GET /reset/abc', 'GET /reset/{token}'],
    ['GET /v1/public/abc', 'GET /v1/public/{token}'],
  ])('replaces the secret after %s', (name, want) => {
    expect(scrubSpanName(name)).toBe(want)
  })

  it('matches secret prefixes case-insensitively', () => {
    expect(scrubSpanName('GET /P/S3CRET')).toBe('GET /P/{token}')
    expect(scrubSpanName('GET /Invite/xyz')).toBe('GET /Invite/{token}')
  })

  it('drops the query string, including the unsubscribe token', () => {
    expect(scrubSpanName('GET /unsubscribe?token=abc')).toBe('GET /unsubscribe')
    expect(scrubSpanName('GET /x?a=1?b=2')).toBe('GET /x')
  })

  it('replaces UUIDs, digit-only segments and 32-hex segments with {id}', () => {
    expect(scrubSpanName('GET /d/123e4567-e89b-12d3-a456-426614174000/e')).toBe('GET /d/{id}/e')
    expect(scrubSpanName('GET /d/12345/e')).toBe('GET /d/{id}/e')
    expect(scrubSpanName('GET /d/0123456789abcdef0123456789ABCDEF')).toBe('GET /d/{id}')
  })

  it('replaces any segment containing @ with {token}', () => {
    expect(scrubSpanName('GET /u/ada@example.com/x')).toBe('GET /u/{token}/x')
    expect(scrubSpanName('GET /u/ada%40example.com')).toBe('GET /u/{token}')
  })

  it('keeps route templates and ordinary words', () => {
    expect(scrubSpanName('GET /d/[diaryId]/entries')).toBe('GET /d/[diaryId]/entries')
    expect(scrubSpanName('GET /v1/diaries/{diary_id}')).toBe('GET /v1/diaries/{diary_id}')
    expect(scrubSpanName('NextNodeServer.runHandler')).toBe('NextNodeServer.runHandler')
  })

  it('reduces outgoing fetch names to the host', () => {
    expect(scrubSpanName('fetch GET https://api.example.com/v1/public/S3CRET?x=1')).toBe(
      'fetch GET api.example.com',
    )
    expect(scrubSpanName('fetch POST http://api:8000/v1/entries/42')).toBe('fetch POST api:8000')
  })
})

describe('ScrubbingExporter', () => {
  it('has the Python HTTP subset plus next.route, next.span_type and next.span_name', () => {
    expect([...ALLOWED_SPAN_ATTRIBUTES].sort()).toEqual(
      [
        'http.method',
        'http.request.method',
        'http.response.status_code',
        'http.route',
        'http.status_code',
        'next.route',
        'next.span_name',
        'next.span_type',
      ].sort(),
    )
  })

  it('drops url and header attributes', () => {
    const { sent } = exportOne(
      span({
        attributes: {
          'http.url': 'https://x/p/S3CRET',
          'http.target': '/p/S3CRET',
          'url.full': 'https://x/p/S3CRET?a=1',
          'next.rsc': true,
          'http.user_agent': 'Mozilla',
          'http.request.header.cookie': 'sid=1',
          'next.route': '/p/[token]',
          'http.method': 'GET',
          'http.status_code': 200,
        },
      }),
    )
    expect(sent.attributes).toEqual({
      'next.route': '/p/[token]',
      'http.method': 'GET',
      'http.status_code': 200,
    })
  })

  it('scrubs next.span_name and next.route values', () => {
    const { sent } = exportOne(
      span({ attributes: { 'next.span_name': 'GET /p/S3CRET', 'next.route': '/p/S3CRET' } }),
    )
    expect(sent.attributes).toEqual({
      'next.span_name': 'GET /p/{token}',
      'next.route': '/p/{token}',
    })
  })

  it('names a request span from its method and route template', () => {
    const { sent } = exportOne(
      span({ name: 'GET /p/S3CRET', attributes: { 'next.route': '/p/[token]' } }),
    )
    expect(sent.name).toBe('GET /p/[token]')
  })

  it('still scrubs the name when there is no route', () => {
    const { sent } = exportOne(span({ name: 'GET /p/S3CRET' }))
    expect(sent.name).toBe('GET /p/{token}')
  })

  it('keeps only service, version, environment and sdk resource attributes', () => {
    const { sent } = exportOne(span())
    expect(sent.resource.attributes).toEqual({
      'service.name': 'web',
      'service.version': 'abc1234',
      'deployment.environment': 'production',
      'telemetry.sdk.language': 'nodejs',
    })
  })

  it('keeps exception events with the type only, and drops other events', () => {
    const t = [1, 5] as [number, number]
    const { sent } = exportOne(
      span({
        events: [
          {
            name: 'exception',
            time: t,
            attributes: {
              'exception.type': 'TypeError',
              'exception.message': 'ada@example.com wrote…',
              'exception.stacktrace': 'at /app/secret.js',
            },
            droppedAttributesCount: 0,
          },
          { name: 'log', time: t, attributes: { message: 'hi' }, droppedAttributesCount: 0 },
        ],
      }),
    )
    expect(sent.events).toHaveLength(1)
    expect(sent.events[0].name).toBe('exception')
    expect(sent.events[0].attributes).toEqual({ 'exception.type': 'TypeError' })
    expect(sent.events[0].time).toEqual(t)
  })

  it('drops the status description but keeps the code', () => {
    const { sent } = exportOne(span())
    expect(sent.status).toEqual({ code: SpanStatusCode.ERROR })
  })

  it('keeps link contexts but drops link attributes', () => {
    const { sent } = exportOne(span({ links: [{ context: CTX, attributes: { who: 'ada' } }] }))
    expect(sent.links).toEqual([{ context: CTX }])
  })

  it('keeps identity and timing so the span still joins its trace', () => {
    const parent: SpanContext = { traceId: 'a'.repeat(32), spanId: 'c'.repeat(16), traceFlags: 1 }
    const { sent } = exportOne(span({ parentSpanContext: parent }))
    expect(sent.spanContext()).toBe(CTX)
    expect(sent.parentSpanContext).toBe(parent)
    expect(sent.startTime).toEqual([1, 0])
    expect(sent.endTime).toEqual([2, 0])
    expect(sent.kind).toBe(SpanKind.SERVER)
    expect(sent.instrumentationScope).toEqual({ name: 'next.js' })
  })

  it('copes with a real span, whose spanContext() needs its own this', () => {
    const fields: Record<string, unknown> = { ...span(), ctx: CTX }
    delete fields.spanContext
    const proto = {
      spanContext(this: { ctx: SpanContext }) {
        return this.ctx
      },
    }
    const real = Object.assign(Object.create(proto), fields)
    const { sent } = exportOne(real as unknown as ReadableSpan)
    expect(sent.spanContext()).toEqual(CTX)
  })

  it('forwards the inner result, and shutdown and flush', async () => {
    const inner: jest.Mocked<SpanExporter> = {
      export: jest.fn((_s, cb) => cb({ code: 0 })),
      shutdown: jest.fn(() => Promise.resolve()),
      forceFlush: jest.fn(() => Promise.resolve()),
    }
    const exporter = new ScrubbingExporter(inner)
    const cb = jest.fn()
    exporter.export([span()], cb)
    expect(cb).toHaveBeenCalledWith({ code: 0 })
    await exporter.forceFlush()
    await exporter.shutdown()
    expect(inner.forceFlush).toHaveBeenCalled()
    expect(inner.shutdown).toHaveBeenCalled()
  })

  it('reports a failed export quietly when the inner exporter throws', () => {
    const inner = {
      export: jest.fn((): never => {
        throw new Error('network down: https://x/p/S3CRET')
      }),
      shutdown: jest.fn(() => Promise.resolve()),
    } as SpanExporter
    const cb = jest.fn()
    const log = jest.spyOn(console, 'error').mockImplementation(() => {})
    expect(() => new ScrubbingExporter(inner).export([span()], cb)).not.toThrow()
    expect(cb).toHaveBeenCalledWith({ code: 1 })
    expect(log).not.toHaveBeenCalled()
    log.mockRestore()
  })

  it('reports a failed export quietly when scrubbing itself throws', () => {
    const inner: jest.Mocked<SpanExporter> = {
      export: jest.fn(),
      shutdown: jest.fn(() => Promise.resolve()),
    }
    const bad = span({ attributes: null })
    const cb = jest.fn()
    expect(() => new ScrubbingExporter(inner).export([bad], cb)).not.toThrow()
    expect(cb).toHaveBeenCalledWith({ code: 1 })
    expect(inner.export).not.toHaveBeenCalled()
  })

  it('swallows a failing flush', async () => {
    const inner: jest.Mocked<SpanExporter> = {
      export: jest.fn(),
      shutdown: jest.fn(() => Promise.reject(new Error('x'))),
      forceFlush: jest.fn(() => Promise.reject(new Error('x'))),
    }
    const exporter = new ScrubbingExporter(inner)
    await expect(exporter.forceFlush()).resolves.toBeUndefined()
    await expect(exporter.shutdown()).resolves.toBeUndefined()
  })
})

describe('otelConfig', () => {
  const inner = { export: jest.fn(), shutdown: jest.fn() } as unknown as SpanExporter

  it('sends no trace headers to anyone: no propagators, no propagate URLs', () => {
    const cfg = otelConfig({ OTEL_EXPORTER_OTLP_ENDPOINT: 'http://c:4318' }, inner)
    expect(cfg.propagators).toEqual(['none'])
    expect(cfg.instrumentationConfig?.fetch?.propagateContextUrls).toEqual([])
    expect(cfg.instrumentationConfig?.fetch?.dontPropagateContextUrls).toEqual(['*'])
  })

  it('adds no span processor of its own, so only the scrubbing exporter can export', () => {
    const cfg = otelConfig({ OTEL_EXPORTER_OTLP_ENDPOINT: 'http://c:4318' }, inner)
    expect(cfg.spanProcessors).toEqual([])
    expect(cfg.traceExporter).toBe(inner)
  })

  it('names the service, version and environment', () => {
    const cfg = otelConfig(
      {
        OTEL_EXPORTER_OTLP_ENDPOINT: 'http://c:4318',
        PD_BUILD_SHA: '7DD413F0000',
        PD_BUILD_TIME: '2026-12-07T00:39:00Z',
        OTEL_DEPLOYMENT_ENVIRONMENT: 'staging',
      },
      inner,
    )
    expect(cfg.serviceName).toBe('web')
    expect(cfg.attributes).toEqual({
      'service.version': '7dd413f',
      'deployment.environment': 'staging',
    })
    expect(cfg.traceExporter).toBe(inner)
  })

  it('falls back to dev and production', () => {
    const cfg = otelConfig({ OTEL_EXPORTER_OTLP_ENDPOINT: 'http://c:4318' }, inner)
    expect(cfg.attributes).toEqual({
      'service.version': 'dev',
      'deployment.environment': 'production',
    })
  })
})
