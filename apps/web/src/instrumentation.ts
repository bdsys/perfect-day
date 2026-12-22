/**
 * Row 81: server-side OpenTelemetry. Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set (dev, CI
 * and tests leave it unset), and only in the Node.js runtime. Everything is imported inside
 * the guard, so with the variable unset nothing of OpenTelemetry is even loaded.
 */
export async function register() {
  if (process.env.NEXT_RUNTIME !== 'nodejs' || !process.env.OTEL_EXPORTER_OTLP_ENDPOINT) return

  const { registerOTel } = await import('@vercel/otel')
  const { OTLPTraceExporter } = await import('@opentelemetry/exporter-trace-otlp-http')
  const { ScrubbingExporter } = await import('@/lib/telemetryScrub')
  const { otelConfig } = await import('@/lib/telemetryConfig')

  // The OTLP exporter reads OTEL_EXPORTER_OTLP_ENDPOINT itself; 5 s so a dead collector
  // can never hold a batch for long.
  const exporter = new ScrubbingExporter(new OTLPTraceExporter({ timeoutMillis: 5000 }))
  registerOTel(otelConfig(process.env, exporter))
}
