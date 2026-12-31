# Perfect Day's edge: Caddy plus the CrowdSec add-on (tracker row 161). Every version is
# fixed; the builder and the final image must be the same Caddy version as xcaddy's argument.
FROM caddy:2.11.9-builder-alpine AS builder
RUN xcaddy build v2.11.9 --with github.com/hslatman/caddy-crowdsec-bouncer/appsec@v0.15.2

FROM caddy:2.11.9-alpine
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
