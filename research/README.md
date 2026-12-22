# What do well-known repos try to reach?

A first look on 22 December 2026, before running anything on OpenShell: 28 popular npm repositories, installed and tested in plain Docker containers with **no network at all**. A tiny DNS server inside the container answered every lookup with "no such name" and wrote it down.

- **26 of 28** installed offline from a cache that was filled without running any install script.
- **15 of 28** passed `npm test` without a network.
- **9 of 28** looked up a name outside the container. **3 of them did so during `npm ci`**, before a single test ran.

None of this is malicious. That is the point: even good repos reach out while you install and test them, and nothing on your screen tells you.

| Repository | `npm ci` | `npm test` | Tried to look up | Why |
|---|---|---|---|---|
| [eslint/eslint](https://github.com/eslint/eslint/tree/5fb4d4699113c06cd1e8b352afba3c89690fdea2) | failed | failed | **during install:** `nodejs.org` 16×, `github.com` 6× | install script of the dependency `re2`: fetch a prebuilt binary from GitHub, then Node headers for a local build |
| [nodemailer/nodemailer](https://github.com/nodemailer/nodemailer/tree/6976ad4f6a7a68f09b9cd7c6df34d63749fe0cd3) | passed | timeout | **during install:** `nodejs.org` 8×<br>in total: `ipv4.single.dev.ethereal.email` 11×, `nodejs.org` 8×, `ipv4.multi.dev.ethereal.email` 4×, `ipv6.single.dev.ethereal.email` 3× and 6 more | install: Node headers for `dtrace-provider`; tests: mail test hosts |
| [npm/node-semver](https://github.com/npm/node-semver/tree/10745038c12c6f98e0079b3f28365f28bf74f8e2) | passed | failed | **during install:** `github.com` 4×<br>in total: `github.com` 8× | looks up GitHub during install and again in the tests |
| [axios/axios](https://github.com/axios/axios/tree/c044b62edc4eca49a19928a12cd480d706054e9f) | passed | failed | `postman-echo.com` 2×, `notexistsurl.in.nowhere` 2×, `localhost` 2× | HTTP client tests |
| [ladjs/superagent](https://github.com/ladjs/superagent/tree/d26bf6ae1a181a00dc71b756d03e8120b92207c4) | passed | passed | `test` 4×, `echo` 4× | tests use the made-up hosts `test` and `echo` |
| [mochajs/mocha](https://github.com/mochajs/mocha/tree/2276e75ae24b99718bf0ef639442d705f05cbbb2) | passed | failed | `registry.npmjs.org` 2816× | the test run asks for the npm registry again and again |
| [node-fetch/node-fetch](https://github.com/node-fetch/node-fetch/tree/8b3320d2a7c07bce4afc6b2bf6c3bbddda85b01f) | passed | failed | `httpbin.org` 4×, `github.com` 2×, `domain.invalid` 2× | HTTP client tests |
| [sindresorhus/got](https://github.com/sindresorhus/got/tree/4167819633e1f340d1279e35a9996676dcbbc35f) | passed | timeout | `example.com` 14×, `unix` 2×, `github.com` 2×, `doesntexist` 2× and 1 more | HTTP client tests |
| [Unitech/pm2](https://github.com/Unitech/pm2/tree/0ee4aa2955066f704cf76eba284affe35e61f508) | passed | timeout | `registry.npmjs.org` 28× | the test run asks for the npm registry |

No lookups, tests passed: lodash/lodash, tj/commander.js, uuidjs/uuid, yargs/yargs, remy/nodemon, motdotla/dotenv, winstonjs/winston, websockets/ws, markedjs/marked, isaacs/rimraf, jaredhanson/passport, expressjs/morgan, http-party/http-server, typicode/json-server.

No lookups, but `npm ci` or `npm test` did not pass in this bare image: debug-js/debug, socketio/socket.io, puppeteer/puppeteer, lovell/sharp, typicode/husky. Typical reasons are a missing browser or no `test` script at the root. That says nothing about the quality of those projects.

## How to read this

- This is a **pre-screen, not an OpenShell run**, and there is no RunReceipt for these 28. It only sees DNS lookups, so direct connections to an IP address would not show up.
- A blocked lookup is often retried, so the counts say "it kept trying", not "it sent that much".
- One run per repository, on one day, at the commit linked above.

Raw data: [`prescreen/results.json`](prescreen/results.json). To repeat it for one repository:

```sh
cd research/prescreen
docker build --build-arg REPO=eslint/eslint -t prescreen .
docker run --rm --network none --dns 127.0.0.1 prescreen bash /run.sh
```
