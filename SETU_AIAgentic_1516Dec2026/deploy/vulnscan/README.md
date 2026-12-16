# Deploying the security-review connector

The image runs `servers/vulnscan_server.py` over streamable HTTP. It holds no model, no API key and
no data. What it needs from a host is small: run a container, give it a public HTTPS URL.

## Build and test it on your computer

```bash
docker build -f deploy/vulnscan/Dockerfile -t vulnscan:local .
docker run --rm --read-only -p 127.0.0.1:8080:8080 -e VULNSCAN_ALLOWED_HOSTS=localhost:8080 vulnscan:local
claude mcp add --transport http vulnscan http://localhost:8080/mcp
```

(Tested: the image builds with hash-checked dependencies, runs as user 10001 on a read-only
filesystem, serves its four tools, refuses a foreign `Host` header with 421 and a body over about
400 KB with 413.)

## What any host must do

| Setting | Value | Why |
|---|---|---|
| Container port | `8080` (or the platform's `PORT`) | The image listens on `$PORT`. |
| `VULNSCAN_ALLOWED_HOSTS` | your public hostname, e.g. `scan.example.com` | Requests with any other `Host` header get 421 (DNS-rebinding check). Without it, every request through your domain is refused. |
| HTTPS | terminated by the platform | Claude's connector page needs an `https://` URL. The server speaks plain HTTP behind it. |
| Instances | **exactly one**, never scaled to zero | MCP sessions live in the server's memory. A second instance, or a restart, ends sessions; the client then has to reconnect. Use sticky routing if you must run more. |
| Disk | none | It writes nothing. Run it read-only. |

Then, in Claude (Settings, Connectors, Add custom connector), paste `https://<your host>/mcp` and leave
the OAuth fields empty.

## Decide before you go public

- **There is no authentication.** Anyone with the URL can send it Python files. The server has no model
  and no tools that reach files, commands or the network, so what they can do is use your CPU and read a
  fixed checklist. Limits per request: 200 KB, 80 functions. Put a **rate limit** in front of it (your
  platform's, or a reverse proxy) before you share the URL widely.
- If it must be private, keep it off the internet and use it from Claude Code on the same network
  (`claude mcp add --transport http ...`), or put it behind your identity provider. Claude's custom
  connector page supports OAuth for that, but this server does not implement OAuth; a gateway in front must.
- Nothing is logged about the code. The host's own access logs will show requests, not their content, unless
  you turn body logging on. Keep it off.
