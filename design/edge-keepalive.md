# Why Caddy drops idle connections after 3 seconds

**Decided:** Andrew, 2026-12-02. **Setting:** `keepalive 3s`, on both backends in `deploy/caddy/Caddyfile.tmpl`.

**In short:** Caddy reuses connections to the app. The app closes a connection that has been unused for 5 seconds. If Caddy sends a save at that same moment, the save fails with a 502 error. With 3 seconds, Caddy always closes first.

## What went wrong

- **17:32:33.815 UTC, 2026-12-02:** the API answered a page load.
- **17:32:38.817:** Andrew saved a poll answer in production. That is 5.002 seconds later.
- Caddy answered 502. Its log said `readfrom tcp ...: write tcp ...: use of closed network connection`.
- The request never reached the API's log, so nothing was saved. The next try, at 17:32:42, worked.
- It was the only server error in the Caddy log from 17:24 to 18:10 UTC. In that time Caddy handled 776 requests: 610 GET, 55 POST, 2 PATCH, and the rest other methods. Earlier logs were gone (tracker row 74).

Polls did not cause it. The setup was the same before polls, and any save could hit it.

## Why it happens

1. Caddy keeps an unused backend connection for 2 minutes by default, so it can reuse it.
2. The API server (uvicorn) closes a connection that has been unused for 5 seconds. The web server (Next on Node) does so after 6 seconds.
3. When a request arrives just as the server closes, Caddy may already have picked that connection.
4. Caddy does not send a POST a second time, because the first copy might have worked and the save would happen twice. So the visitor gets a 502.

The window is a few thousandths of a second, so it is rare and hard to repeat by hand.

## How we know

**Reproduced on 2026-12-02** with Caddy v2.11.9 (the live version) in front of uvicorn 0.54.0, in throwaway containers. Each test sent a request, waited, then sent a POST, over 30 connections at a time.

| Setup | Wait before the POST | Failed |
|---|---|---|
| Caddy default (2 minutes) | 5 s, within about 12 ms | 1 of 540 |
| Caddy default (2 minutes) | 5 s, aimed more tightly (2 ms before to 3 ms after) | **15 of 1,080** |
| Caddy default (2 minutes) | 4 s and 6 s (control) | 0 of 360 |
| **Caddy 3 s** | 5 s, aimed more tightly | **0 of 1,080** |
| Caddy 3 s | 3 s and 5 s, within about 12 ms | 0 of 840 |
| Website, Caddy default | 6.005 s, 4 ms before to 6 ms after | **13 of 900** |
| **Website, Caddy 3 s** | 6.005 s, same aim | **0 of 900** |

The first five rows are the API; the API rows used a small stand-in app on the real uvicorn, and the website rows used the real website image. Five of the 15 API failures had the same error text as the live one. The others were the same kind: `connection reset by peer`, `broken pipe`, `server closed idle connection`.

**When each server closes an unused connection,** measured three times each: API 5.0 s, web 6.0 s. Node v26.14.0 sets 5 s and then waits 1 s more.

## Why 3 seconds

- It is 2 seconds below the API's limit, so a small delay or clock difference does not matter.
- It still reuses connections within a burst of requests, such as loading a page.
- It is one setting in one file, and covers the API and the website.

**What it costs:** a new connection when someone pauses 3 seconds or more. Caddy and the app are on the same machine and speak plain HTTP, so this should take well under a millisecond. We did not measure it on the NUC. Connections from visitors to Cloudflare and into the house are not affected.

## What we turned down

| Option | Why not |
|---|---|
| Keep 2 minutes | Leaves the bug |
| Caddy at 5 seconds | Same limit as the API, so either side can close first. Not tested |
| Caddy at 4 seconds | Only 1 second of margin, with little gained. Not tested |
| Raise the app's limits above 2 minutes | Two settings in two places that must stay matched with a third. Someone can break the match without noticing |
| Turn reuse off | Every request pays for a new connection |
| Have Caddy retry POSTs | A save could happen twice |

## What this does not fix

- A save in flight while the app restarts, such as during a deploy.
- The same kind of race on other links: visitor to Cloudflare, Cloudflare to the FortiGate, FortiGate to Caddy. We have seen no sign of it there.
- An app that crashes or is too busy to answer.

## When to look at this again

- **502s come back** in the Caddy log on POST, PATCH or DELETE, away from a deploy. Check the gap since the previous request to the same backend. About 3 seconds, or a round number, points here.
- **Either server's limit changes:** a uvicorn or Node upgrade, `--timeout-keep-alive`, or `KEEP_ALIVE_TIMEOUT`. Keep Caddy at least 1.5 seconds below.
- **A new backend is added** to the Caddy file. It needs the setting too.
- **Traffic grows a lot,** and new connections show up as CPU or delay.
- **Caddy changes** how `keepalive` works. It is documented in [Caddy's reverse_proxy page](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy).

To count requests and errors by method in the Caddy log, which starts at the last deploy (`5xx` are the errors):

```bash
docker logs perfect-day-edge-1 2>&1 | python3 -c '
import sys, json, collections
c = collections.Counter()
for line in sys.stdin:
    try: d = json.loads(line)
    except ValueError: continue
    if d.get("msg") == "handled request": c[d["request"]["method"], d["status"] // 100] += 1
for (method, status), n in sorted(c.items()): print(method, f"{status}xx", n)'
```

## How it is tested

- `scripts/nuc/tests/edge-client-ip.test.sh` runs the real Caddy file. It checks that a connection is reused after 1 second and not after 4, for both backends.
- `apps/api/tests/unit/test_edge_keepalive.py` fails if Caddy's limit is not at least 1.5 seconds below the app's. It reads uvicorn's real default, so an upgrade that lowers it is caught. Node's default is written into the test, so check it by hand after a Node upgrade.

## How to undo it

Remove the two `transport http { ... }` blocks from `deploy/caddy/Caddyfile.tmpl`, remove their tests, and deploy. No data is involved. Undoing it brings the rare 502s back.

**`50-rollback.sh` does not undo this.** It keeps the current Caddy file on purpose.
