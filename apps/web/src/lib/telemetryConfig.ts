/**
 * Row 81: the @vercel/otel configuration for the web server (used by instrumentation.ts).
 *
 * No trace context goes to anyone: no propagators (so nothing is injected into our API calls
 * or anyone else's, and nothing inbound is trusted), and the fetch instrumentation is told
 * to propagate to no URL. The API ignores inbound trace context, and the rule is no new
 * headers to third parties.
 */
import { SpanKind, type Attributes } from '@opentelemetry/api'
import type { Configuration } from '@vercel/otel'
import {
  AlwaysOnSampler,
  ParentBasedSampler,
  SamplingDecision,
  type Sampler,
  type SamplingResult,
  type SpanExporter,
} from '@opentelemetry/sdk-trace-base'
import { buildInfo } from '@/lib/buildInfo'

/**
 * The admin panel's "web answers" probe (apps/api/app/admin/sources.py, WEB_PROBE_PATH), asked
 * each time the panel checks the site: never traced, so polling doesn't drown real traffic. A
 * route of its own (app/healthz/route.ts), so nobody's real request is left out with it.
 */
export const WEB_PROBE_PATH = '/healthz'

/**
 * Drops a request for WEB_PROBE_PATH, whatever its parent; the rest follow their parent, and a
 * request with none is sampled, as the default (always on) did. So everything under a dropped
 * probe is dropped too. Next starts each request's span with `http.target` (path and query),
 * before it knows the route.
 */
class SkipProbe implements Sampler {
  private readonly rest = new ParentBasedSampler({ root: new AlwaysOnSampler() })

  shouldSample(...args: Parameters<Sampler['shouldSample']>): SamplingResult {
    const [, , , kind, attributes] = args
    if (kind === SpanKind.SERVER && isProbe(attributes)) {
      return { decision: SamplingDecision.NOT_RECORD }
    }
    return this.rest.shouldSample(...args)
  }

  toString(): string {
    return 'SkipProbe'
  }
}

function isProbe(attributes: Attributes): boolean {
  const target = attributes['http.target']
  return typeof target === 'string' && target.split('?', 1)[0] === WEB_PROBE_PATH
}

export function otelConfig(
  env: Record<string, string | undefined>,
  traceExporter: SpanExporter,
): Configuration {
  return {
    serviceName: 'web',
    attributes: {
      'service.version': buildInfo(env)?.sha ?? 'dev',
      // One per server process, as the API's (telemetry.py): two never share a series.
      'service.instance.id': globalThis.crypto.randomUUID().replaceAll('-', ''),
      'deployment.environment': env.OTEL_DEPLOYMENT_ENVIRONMENT || 'production',
    },
    traceSampler: new SkipProbe(),
    traceExporter,
    // Without this, the default "auto" processor adds a second, unscrubbed OTLP exporter of
    // its own whenever OTEL_EXPORTER_OTLP_ENDPOINT is set. Only ours may export.
    spanProcessors: [],
    propagators: ['none'],
    instrumentationConfig: {
      fetch: { propagateContextUrls: [], dontPropagateContextUrls: ['*'] },
    },
  }
}
