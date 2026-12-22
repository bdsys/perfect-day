/**
 * Row 81: the @vercel/otel configuration for the web server (used by instrumentation.ts).
 *
 * No trace context goes to anyone: no propagators (so nothing is injected into our API calls
 * or anyone else's, and nothing inbound is trusted), and the fetch instrumentation is told
 * to propagate to no URL. The API ignores inbound trace context, and the rule is no new
 * headers to third parties.
 */
import type { Configuration } from '@vercel/otel'
import type { SpanExporter } from '@opentelemetry/sdk-trace-base'
import { buildInfo } from '@/lib/buildInfo'

export function otelConfig(
  env: Record<string, string | undefined>,
  traceExporter: SpanExporter,
): Configuration {
  return {
    serviceName: 'web',
    attributes: {
      'service.version': buildInfo(env)?.sha ?? 'dev',
      'deployment.environment': env.OTEL_DEPLOYMENT_ENVIRONMENT || 'production',
    },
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
