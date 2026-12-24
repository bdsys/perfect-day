/**
 * Row 81: what the web server's performance telemetry may carry out of the house.
 *
 * Mirrors apps/api/app/core/telemetry_scrub.py. An ALLOWLIST: every span attribute not named
 * below is dropped, so a new instrumentation attribute can never leak by default. Span names
 * lose ids and link secrets, and exceptions keep their type only (never message, stack or
 * status text), because those can hold a diary's words or a person's address. This server
 * renders pages whose address is a secret (/p/, /s/, /invite/, /confirm/, /reset/, /restore/,
 * /unsubscribe?token=), so every name and route-like value is scrubbed fail-closed.
 */
import type { Attributes, Link } from '@opentelemetry/api'
import { resourceFromAttributes, type Resource } from '@opentelemetry/resources'
import type { ReadableSpan, SpanExporter } from '@opentelemetry/sdk-trace-base'

export const ALLOWED_SPAN_ATTRIBUTES: ReadonlySet<string> = new Set([
  'http.method',
  'http.request.method',
  'http.status_code',
  'http.response.status_code',
  'http.route',
  'next.route',
  'next.span_type',
  'next.span_name',
])
// Attributes whose value is a path or a span name: run through scrubSpanName.
const NAME_LIKE = new Set(['http.route', 'next.route', 'next.span_name'])

const RESOURCE_KEYS = new Set([
  'service.name',
  'service.version',
  'service.instance.id',
  'deployment.environment',
])
const RESOURCE_PREFIX = 'telemetry.sdk.'

// @opentelemetry/core's ExportResultCode, which is not a direct dependency.
const FAILED = { code: 1 }

const UUID = /[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/g
// The secret after a private-link prefix. A route template such as /p/[token] is not a
// secret, but only when it is the whole segment: /p/{x}S3CRET is scrubbed.
const TOKEN_PATH = new RegExp(
  String.raw`(\/(?:p|s|invite|confirm|reset|restore|v1\/public)\/)` +
    String.raw`(?!(?:\[[^/\]\s?]*\]|\{[^/}\s?]*\})(?:[/\s?]|$))[^/\s?]+`,
  'gi',
)
const FETCH_NAME = /^fetch\s+(\S+)\s+[A-Za-z][A-Za-z0-9+.-]*:\/\/([^/\s?#]*)/i
const REQUEST_NAME = /^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) /

function scrubSegment(segment: string): string {
  if (/^\d+$/.test(segment) || /^[0-9a-fA-F]{32}$/.test(segment)) return '{id}'
  if (segment.includes('@') || /%40/i.test(segment)) return '{token}'
  return segment
}

/** No query string, no ids, no link secrets, no addresses. */
export function scrubSpanName(name: string): string {
  // Outgoing fetches are named with the whole URL; only the host is kept.
  const fetchName = FETCH_NAME.exec(name)
  if (fetchName) return `fetch ${fetchName[1]} ${fetchName[2].split('@').pop()}`
  let out = name.split('?', 1)[0]
  out = out.replace(UUID, '{id}')
  out = out.replace(TOKEN_PATH, '$1{token}')
  return out.split('/').map(scrubSegment).join('/')
}

function scrubAttributes(attrs: Attributes): Attributes {
  const out: Attributes = {}
  for (const [key, value] of Object.entries(attrs)) {
    if (!ALLOWED_SPAN_ATTRIBUTES.has(key)) continue
    out[key] = NAME_LIKE.has(key) && typeof value === 'string' ? scrubSpanName(value) : value
  }
  return out
}

function scrubResource(resource: Resource): Resource {
  const kept: Record<string, string | number | boolean> = {}
  for (const [key, value] of Object.entries(resource.attributes)) {
    if (value === undefined || !(RESOURCE_KEYS.has(key) || key.startsWith(RESOURCE_PREFIX))) continue
    if (Array.isArray(value)) continue
    kept[key] = value as string | number | boolean
  }
  return resourceFromAttributes(kept, { schemaUrl: resource.schemaUrl })
}

function scrubEvents(events: ReadableSpan['events']): ReadableSpan['events'] {
  return events
    .filter((e) => e.name === 'exception')
    .map((e) => {
      const type = e.attributes?.['exception.type']
      return {
        name: e.name,
        time: e.time,
        attributes: type === undefined ? {} : { 'exception.type': type },
        droppedAttributesCount: 0,
      }
    })
}

// Instrumentation scopes: the libraries' own names. Anything else is renamed, and no scope
// keeps its attributes.
const SCOPE_NAME =
  /^(?:next\.js|@vercel\/otel(?:\/[a-z-]+)?|@opentelemetry\/instrumentation-[a-z0-9-]+)$/
const SCOPE_VERSION = /^[0-9A-Za-z.+-]{1,32}$/
const SCOPE_SCHEMA = /^https:\/\/opentelemetry\.io\/schemas\/[0-9.]{1,16}$/

type Scope = ReadableSpan['instrumentationScope']

function scrubScope(scope: Scope): Scope {
  if (!SCOPE_NAME.test(scope.name)) return { name: 'other' }
  const keepVersion = scope.version !== undefined && SCOPE_VERSION.test(scope.version)
  const keepSchema = scope.schemaUrl !== undefined && SCOPE_SCHEMA.test(scope.schemaUrl)
  return {
    name: scope.name,
    ...(keepVersion ? { version: scope.version } : {}),
    ...(keepSchema ? { schemaUrl: scope.schemaUrl } : {}),
  }
}

function scrubLinks(links: ReadableSpan['links']): Link[] {
  return links.map((l) => ({ context: l.context }))
}

/**
 * A request span is named from its method and route template, never the real path. Without a
 * route template it keeps its method only: fail closed, as the API does (a path that matches no
 * route can hold anything).
 */
function scrubName(span: ReadableSpan): string {
  const route = span.attributes['next.route']
  const method = REQUEST_NAME.exec(span.name)
  if (method) return typeof route === 'string' ? `${method[1]} ${scrubSpanName(route)}` : method[1]
  return scrubSpanName(span.name)
}

function scrubSpan(span: ReadableSpan): ReadableSpan {
  // A real span's spanContext() needs its `this`; the copy gets a plain function.
  const context = span.spanContext()
  return {
    name: scrubName(span),
    kind: span.kind,
    spanContext: () => context,
    parentSpanContext: span.parentSpanContext,
    startTime: span.startTime,
    endTime: span.endTime,
    status: { code: span.status.code },
    attributes: scrubAttributes(span.attributes),
    links: scrubLinks(span.links),
    events: scrubEvents(span.events),
    duration: span.duration,
    ended: span.ended,
    resource: scrubResource(span.resource),
    instrumentationScope: scrubScope(span.instrumentationScope),
    droppedAttributesCount: 0,
    droppedEventsCount: 0,
    droppedLinksCount: 0,
  }
}

/**
 * Wraps the real exporter; it only ever sees scrubbed copies. Nothing here throws into the
 * app or logs: a failure is reported to the processor as a failed export, silently.
 */
export class ScrubbingExporter implements SpanExporter {
  constructor(private readonly inner: SpanExporter) {}

  export(spans: ReadableSpan[], resultCallback: Parameters<SpanExporter['export']>[1]): void {
    let scrubbed: ReadableSpan[]
    try {
      scrubbed = spans.map(scrubSpan)
      this.inner.export(scrubbed, resultCallback)
    } catch {
      resultCallback(FAILED)
    }
  }

  async forceFlush(): Promise<void> {
    try {
      await this.inner.forceFlush?.()
    } catch {
      /* never into the app */
    }
  }

  async shutdown(): Promise<void> {
    try {
      await this.inner.shutdown()
    } catch {
      /* never into the app */
    }
  }
}

