# syntax=docker/dockerfile:1

# ---- deps ----
FROM node:26-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
# npm ci installs exactly what package-lock.json says, and fails if it is out of date.
RUN npm ci

# ---- builder ----
FROM node:26-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ENV NEXT_TELEMETRY_DISABLED=1
# NEXT_PUBLIC_* values are inlined into the browser bundle by `next build`.
# Setting them on the running container has no effect, so they must be passed
# as build arguments. Without NEXT_PUBLIC_API_URL the bundle calls localhost:8000.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ARG NEXT_PUBLIC_GOOGLE_CLIENT_ID=
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL} \
    NEXT_PUBLIC_GOOGLE_CLIENT_ID=${NEXT_PUBLIC_GOOGLE_CLIENT_ID}
RUN npm run build

# ---- runner ----
FROM node:26-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs

COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs
EXPOSE 3000
ENV PORT=3000

# Row 99: which build this is, for the footer (read at request time by app/version/route.ts).
# Set by scripts/nuc/40-update.sh; empty in dev. Last, so a new stamp rebuilds only this layer.
ARG BUILD_SHA=
ARG BUILD_TIME=
ENV PD_BUILD_SHA=${BUILD_SHA} \
    PD_BUILD_TIME=${BUILD_TIME}

CMD ["node", "server.js"]
