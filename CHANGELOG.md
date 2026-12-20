# Changelog

## [1.8.0](https://github.com/relaycraft/relaycraft/compare/v1.7.1...v1.8.0) (2026-12-20)

### What's new

- Traffic search shows how many loaded requests were checked. If a search fails, you can retry it. Requests with unavailable bodies no longer count as proof that a term is absent.
- Interrupted imports keep the requests already saved. The session list shows which imports are incomplete.
- Request and response details flag unavailable bodies. RelayCraft warns before you reuse incomplete data and prevents replaying a storage placeholder as a request body.

### Performance and reliability

- Large sessions use indexed reads for incremental polling. Browsing history keeps live capture and breakpoint handling running independently.
- Session summaries refresh less often when the switcher is closed. Repeated detail requests share a read, and late responses no longer restore a cleared selection.
- Importing the same file again preserves the original capture. Separate request and response files prevent large bodies from overwriting each other, and stream updates retain earlier SSE events.
- HAR and RelayCraft exports read stored bodies in batches. If required data is missing or writing fails, the previous export stays intact.

### Search scope and upgrade notes

- History opens the first 5,000 requests. Header and body filters check up to 5,000 loaded candidates using literal text. Body search skips external files.
- Before downgrading, quit RelayCraft and back up the entire `traffic` directory. Earlier versions can delete newly imported requests based on their original age. Content already overwritten by an earlier version cannot be recovered.

## [1.7.1](https://github.com/relaycraft/relaycraft/compare/v1.6.2...v1.7.1) (2026-11-15)

Includes everything intended for 1.7.0 (tag build failed on Tauri plugin
version mismatch) plus the dependency alignment fix.

### Bug Fixes

* accept camelCase groupId in save_all_rules payload ([c5090d6](https://github.com/relaycraft/relaycraft/commit/c5090d6abfc6d6072404fe8fc9433b552e79ffce))
* complete post-import sync and audit the unknown MCP tool path ([f164c99](https://github.com/relaycraft/relaycraft/commit/f164c99417ece2cb1e1871670cd441186feaea4c))
* **deps:** align Tauri plugin crates with npm majors ([f4354be](https://github.com/relaycraft/relaycraft/commit/f4354be3734b2acd92df9edda9f5951c0313a2a3))
* require MCP token for all tools and stop exposing the AI key ([2036eb5](https://github.com/relaycraft/relaycraft/commit/2036eb56230df162effe89e5501c863e24fa935a))
* sync runtime state after snapshot import and close audit gaps ([fd8875b](https://github.com/relaycraft/relaycraft/commit/fd8875bda6a21a6cc2acb41a9b5fbf1d8dc268bc))

### Features

* add config snapshot import/export to privacy settings ([d45d04a](https://github.com/relaycraft/relaycraft/commit/d45d04af51e679da1efbdb29092c8a8d233b16fa))
* add per-process attribution, filtering, and capture scope ([fd0afb9](https://github.com/relaycraft/relaycraft/commit/fd0afb9cd394d7a046892b74852def4d8c0a39e5))
* add security & privacy settings page with AI usage insight ([1acca7e](https://github.com/relaycraft/relaycraft/commit/1acca7e0e9b9adae79b533c7b1292fffd3859777))
* record structured audit events and add audit viewer ([69a6319](https://github.com/relaycraft/relaycraft/commit/69a6319fc365fc2a0a0b119faa1cf43c12e718f1))
* shorten traffic source labels and use real browser marks ([a1f8509](https://github.com/relaycraft/relaycraft/commit/a1f8509e5147ab88eb3800306b363ba9fe2ca54e))

# [1.7.0](https://github.com/relaycraft/relaycraft/compare/v1.6.2...v1.7.0) (2026-11-15)

Tag build failed; shipped as 1.7.1. See that release for the full notes.

## [1.6.2](https://github-relaycraft/relaycraft/relaycraft/compare/v1.6.1...v1.6.2) (2026-10-14)

### Bug Fixes

* restore theme colors that never painted ([95d2e85](https://github-relaycraft/relaycraft/relaycraft/commit/95d2e85b2271a8d28bf998ef854f91444091b7f3))

### Performance Improvements

* merge traffic indices instead of resorting the window ([640aff8](https://github-relaycraft/relaycraft/relaycraft/commit/640aff840b968ac4143222156dc861f42cac0b74))

## [1.6.1](https://github-relaycraft/relaycraft/relaycraft/compare/v1.6.0...v1.6.1) (2026-10-10)

### Bug Fixes

* **build:** ship a single CodeMirror state instance ([9bbcb1f](https://github-relaycraft/relaycraft/relaycraft/commit/9bbcb1f5a8ad2e211f0bb2908d369f15b34870b3))

# [1.6.0](https://github-relaycraft/relaycraft/relaycraft/compare/v1.5.1...v1.6.0) (2026-10-10)

### Bug Fixes

* **plugins:** restore mocks after failed updates ([80d6312](https://github-relaycraft/relaycraft/relaycraft/commit/80d6312b8da9adc28cd815e232fffc3bfc73c79c))
* **rules:** preserve groups in JSON bundles ([11f55ec](https://github-relaycraft/relaycraft/relaycraft/commit/11f55ec91856060804f27a9ef3117ad711b60976))
* **rules:** stage rule files before replacing them ([b6ed545](https://github-relaycraft/relaycraft/relaycraft/commit/b6ed5450e852083f8201a45e0c916d816ebff5f4))

### Features

* **plugins:** expose owned mocks for editing ([fe96d13](https://github-relaycraft/relaycraft/relaycraft/commit/fe96d13678e03a81ba9a048c846cfbe793f60da8))
* **plugins:** let plugins disable owned mocks ([f5e83f4](https://github-relaycraft/relaycraft/relaycraft/commit/f5e83f49994fda14f4ba691715e9c0fd9fa287fd))
* **rules:** add disabled starter templates ([78d7ada](https://github-relaycraft/relaycraft/relaycraft/commit/78d7ada738c5e741609753cad0cbda277f139388))
* **traffic:** export reviewed local diagnostics ([3a0f983](https://github-relaycraft/relaycraft/relaycraft/commit/3a0f983e9e192b8d412438902b4654eaf0afc881))

## [1.5.1](https://github-relaycraft/relaycraft/relaycraft/compare/v1.5.0...v1.5.1) (2026-09-08)

### Bug Fixes

* **ui:** prevent horizontal overflow in setup guide modal ([dca5ce6](https://github-relaycraft/relaycraft/relaycraft/commit/dca5ce657c16a08961928729769e0ab66403792c))
* **ui:** show tooltip for truncated latest activity in AI timeline ([2075549](https://github-relaycraft/relaycraft/relaycraft/commit/207554988657230b72385ac06c6fe97ce8301246))

### Features

* **ai:** refresh default models across providers ([82aa019](https://github-relaycraft/relaycraft/relaycraft/commit/82aa01975cc2435fa8a883cfb64472eb23b2b3ec))

# [1.5.0](https://github-relaycraft/relaycraft/relaycraft/compare/v1.4.2...v1.5.0) (2026-08-24)

### Bug Fixes

* **engine:** only treat loopback /_relay requests as internal ([3beaf50](https://github-relaycraft/relaycraft/relaycraft/commit/3beaf5039827216c4f04575255b4eef365c6841b))
* **proxy:** kill only our own engine processes during cleanup ([071e840](https://github-relaycraft/relaycraft/relaycraft/commit/071e8407b9288ad839576d4f2f792c78293c5b86))
* **runtime:** harden engine cleanup, plugin quota, and audit logs ([b77e2fe](https://github-relaycraft/relaycraft/relaycraft/commit/b77e2fed62545412c2fbd3a2490ec156f61f0e1a))
* **runtime:** harden logging and concurrency paths ([e1da4ef](https://github-relaycraft/relaycraft/relaycraft/commit/e1da4ef2ce83efea20073842fab70f3209e7b4a2))
* **ui:** repair theme tokens, layering, and contrast issues ([9afe645](https://github-relaycraft/relaycraft/relaycraft/commit/9afe6450ffbc29d4861e15a0af6ff3e6da1ee994))

### Features

* **plugins:** add permission, compatibility and runtime visibility ([67c2a8d](https://github-relaycraft/relaycraft/relaycraft/commit/67c2a8da62b485236739a86f5216a029537fcf45))
* **plugins:** enforce storage quotas ([b8584a6](https://github-relaycraft/relaycraft/relaycraft/commit/b8584a68b35654369e654ed906b42acc21cad455))
* **plugins:** register subscribable host events in the contract registry ([7704761](https://github-relaycraft/relaycraft/relaycraft/commit/77047615fcd77f782477a0c15a3008d1458c2cd2))
* **plugins:** validate manifests at install and clean up data on uninstall ([e005a3f](https://github-relaycraft/relaycraft/relaycraft/commit/e005a3f8c200ea498df5eb363295990b1471bab1))
* **traffic:** inspect captured gRPC unary calls ([ca732bb](https://github-relaycraft/relaycraft/relaycraft/commit/ca732bb8b6d19cbfd58dadd59138bdc9a1393c59))

## [1.4.2](https://github-relaycraft/relaycraft/relaycraft/compare/v1.4.1...v1.4.2) (2026-08-16)

### Bug Fixes

* **windows:** resolve PowerShell via absolute path for cert ops ([8e22629](https://github-relaycraft/relaycraft/relaycraft/commit/8e2262926a870d4568aed3cfa4148e181bd47fff))

## [1.4.1](https://github-relaycraft/relaycraft/relaycraft/compare/v1.4.0...v1.4.1) (2026-07-26)

### Bug Fixes

* add no-proxy to MCP and WS-inject engine loopback clients ([6f3da51](https://github-relaycraft/relaycraft/relaycraft/commit/6f3da5185ee28e28c389778e0fa89ebfae89c47b))
* **ci:** set up node before pnpm for self-hosted runners ([29c4f75](https://github-relaycraft/relaycraft/relaycraft/commit/29c4f75df37e6ef4ae24bb275fcbfe4d017f9015))
* convert ineffective dynamic imports to static imports ([20e2f1b](https://github-relaycraft/relaycraft/relaycraft/commit/20e2f1b69546cdc963d09974e2eacc815d0b23f5))

# [1.4.0](https://github-relaycraft/relaycraft/relaycraft/compare/v1.3.0...v1.4.0) (2026-07-26)


### Bug Fixes

* declare forward listener explicitly when share mode is set ([002a2a1](https://github-relaycraft/relaycraft/relaycraft/commit/002a2a117d911545b2021f4c54417d2eaec51db3))
* route app HTTP through upstream proxy setting, not system proxy ([6013753](https://github-relaycraft/relaycraft/relaycraft/commit/6013753eb6ba126dc7df6aa0e93dc7296bb17eee))
* use virtualized code editor for large rule content fields ([d8402e4](https://github-relaycraft/relaycraft/relaycraft/commit/d8402e416f0b210fdfa8f2f7d96468697de7af87))


### Features

* add share entry via mitmproxy reverse mode ([d0aeb5f](https://github-relaycraft/relaycraft/relaycraft/commit/d0aeb5f4f4867c4bbfb01cd9bf830d89dd519c5f))
* add traffic path panel to status bar ([464b3f6](https://github-relaycraft/relaycraft/relaycraft/commit/464b3f6788c369890d07cc3bef0ae2cdb0485aa4))


### Performance Improvements

* **tauri:** tail-read log file instead of copying full file ([2f022ea](https://github-relaycraft/relaycraft/relaycraft/commit/2f022ea50ca37cf784303ac66f0c85fa8da0f97b))

# [1.3.0](https://github-relaycraft/relaycraft/relaycraft/compare/v1.2.2...v1.3.0) (2026-06-21)


### Bug Fixes

* database reset fails due to calling standalone functions as methods ([db70035](https://github-relaycraft/relaycraft/relaycraft/commit/db700353aaa13b4a278ed9ef47b53d73f67ef464))


### Features

* mobile traffic source identification and connectivity diagnostics ([889bce1](https://github-relaycraft/relaycraft/relaycraft/commit/889bce1f765317df95963cb533d41b393861d366))

## [1.2.2](https://github-relaycraft/relaycraft/relaycraft/compare/v1.2.1...v1.2.2) (2026-05-31)


### Bug Fixes

* stability improvements for config, DB, polling, plugins, and memory ([0fccf04](https://github-relaycraft/relaycraft/relaycraft/commit/0fccf04007f3579cb21136aa663ce5589ce67917))


### Features

* add database reset to advanced settings ([59084a0](https://github-relaycraft/relaycraft/relaycraft/commit/59084a0b1f7ee42cdca83e92ef109fd130154058))
* surface script load failures in the UI ([813a9b7](https://github-relaycraft/relaycraft/relaycraft/commit/813a9b7f243b974ca8557597fd8ce3f16e8d9006))

## [1.2.1](https://github-relaycraft/relaycraft/relaycraft/compare/v1.2.0...v1.2.1) (2026-05-22)


### Bug Fixes

* unify bundle id and harden macOS release signing ([1aae0b7](https://github-relaycraft/relaycraft/relaycraft/commit/1aae0b770c8bd497901934b0cabdc239f6ff89df))
* **windows:** suppress plugin IDs in taskbar jump list ([6103b3d](https://github-relaycraft/relaycraft/relaycraft/commit/6103b3da9587dfbbb8e7a73d97c76931d8f8b771))

# [1.2.0](https://github-relaycraft/relaycraft/relaycraft/compare/v1.1.2...v1.2.0) (2026-05-19)


### Bug Fixes

* **mcp:** narrow Zustand subscriptions to avoid over-rendering ([93b4276](https://github-relaycraft/relaycraft/relaycraft/commit/93b4276b1e9a98d5d7610988a2de29c1046733f0))


### Features

* **mcp:** add debug visibility for external AI tool activity ([76d6b59](https://github-relaycraft/relaycraft/relaycraft/commit/76d6b59fd0a7afa81c8f4e0e3db12270779cf7bd))
* **mcp:** improve tool ergonomics for AI clients ([788094c](https://github-relaycraft/relaycraft/relaycraft/commit/788094c31367316a393cccd6842b726fca33119c))

## [1.1.2](https://github-relaycraft/relaycraft/relaycraft/compare/v1.1.1...v1.1.2) (2026-05-13)


### Bug Fixes

* **notifications:** show plugin manifest names in the notification center and tighten panel density ([83d3847](https://github.com/relaycraft/relaycraft/commit/83d3847))
* **settings:** isolate the in-app updater dialog, dedupe release-note noise, and block dismiss during install ([8033be6](https://github.com/relaycraft/relaycraft/commit/8033be6))


### Chores

* relicense from AGPLv3 to GPLv3 ([2c6706d](https://github.com/relaycraft/relaycraft/commit/2c6706d))
* **release:** include package.json and tauri.conf.json in bump-extra-files ([7273aa6](https://github.com/relaycraft/relaycraft/commit/7273aa6))

## [1.1.1](https://github-relaycraft/relaycraft/relaycraft/compare/v1.1.0...v1.1.1) (2026-05-03)


### Bug Fixes

* avoid false restart prompts after app relaunch ([ed1755f](https://github-relaycraft/relaycraft/relaycraft/commit/ed1755f3018b1929c6f73c1361941f0b7e7fd921))
* **engine:** align response status/content-type handling with UI model ([42a9abf](https://github-relaycraft/relaycraft/relaycraft/commit/42a9abf66ee3058cff3d80c66b81d7abf9185d2d))
* **engine:** serialize flowdb maintenance writes to prevent sqlite locks ([3d0d7e7](https://github-relaycraft/relaycraft/relaycraft/commit/3d0d7e7bb5d94c4a2e1ab56d8debc6a3341c3495))
* **test:** repair mock paths and localStorage after module refactoring ([4ecd38e](https://github-relaycraft/relaycraft/relaycraft/commit/4ecd38e57ef6bec3c35de8726a31012e8195de85))


### Features

* enforce commit message quality gates and AI commit workflow ([209f98d](https://github-relaycraft/relaycraft/relaycraft/commit/209f98d493da8c0885a270c7e521f556fdd4881d))

All notable changes to this project will be documented in this file. See [release-it](https://github.com/release-it/release-it) for commit guidelines.

## [1.1.0](https://github.com/relaycraft/relaycraft/compare/v1.0.2...v1.1.0) (2026-04-19)


### Features

* complete tool-calling pipeline and stabilize assistant generation ([2615b8b](https://github.com/relaycraft/relaycraft/commit/2615b8ba14f8e7648c2445378b49b69f7fb7e14c))
* complete websocket edit and resend capability ([390ded7](https://github.com/relaycraft/relaycraft/commit/390ded7a6e653bc98aa9fb80ff14b4d8a6abac3d))
* consolidate command center and AI platform upgrades with safer execution routing ([ec08a3c](https://github.com/relaycraft/relaycraft/commit/ec08a3ca0480cba900a2803379ab3c471a7f7e5d))
* implement robust SSE event display and history replay capabilities ([e37b1a6](https://github.com/relaycraft/relaycraft/commit/e37b1a67ce659bc1e465dd12eda97eae6372db45))
* optimize ai provider architecture and switching behavior ([f389c74](https://github.com/relaycraft/relaycraft/commit/f389c747aedbe10015ba96098e702ba56fbaf9f5))


### Bug Fixes

* enforce storage permission checks with temporary storage allowlist ([52e1319](https://github.com/relaycraft/relaycraft/commit/52e1319ece4f39607b7f196a51178193dd7b815c))
* make command center answers safer with full traffic stats and conservative context carry ([17a00a1](https://github.com/relaycraft/relaycraft/commit/17a00a17f83bf2a30544d65d691d4c33ac074946))
* prevent duplicate ai context injection and harden ai usage fallback ([6499f3d](https://github.com/relaycraft/relaycraft/commit/6499f3d191c7992d9d1ef3f9474b8d8d4a90ca06))
* reduce GPU and compositing cost in the desktop shell ([40d9921](https://github.com/relaycraft/relaycraft/commit/40d992177db8ec73b7b134c28e3f023e09c9b855)), closes [#41](https://github.com/relaycraft/relaycraft/issues/41)

### [1.0.2](https://github.com/relaycraft/relaycraft/compare/v1.0.1...v1.0.2) (2026-04-14)


### Bug Fixes

* render telemetry URLs reliably in traffic views ([437270f](https://github.com/relaycraft/relaycraft/commit/437270f3483fd993ca42b53d379e953eb07e2349))


### Performance Improvements

* faster tab switches via mounted panels and selective store reads ([4319c0a](https://github.com/relaycraft/relaycraft/commit/4319c0a8032f1db5cc57ec0bf75b8134a99c004d))
* smoother traffic list scroll with fixed Virtuoso row height ([6844075](https://github.com/relaycraft/relaycraft/commit/6844075a0d4e30720c70780f9f6846ffeec5e8fb))

### [1.0.1](https://github.com/relaycraft/relaycraft/compare/v1.0.0...v1.0.1) (2026-04-06)


### Bug Fixes

* map Windows updater targets to specific -msi and -nsis keys to prevent cross-installation ([705c4ab](https://github.com/relaycraft/relaycraft/commit/705c4ab731a89305352323f546afbe940b3182dd))
* resolve broken theme preview images by allowing RelayCraft raw GitHub source in CSP ([047acad](https://github.com/relaycraft/relaycraft/commit/047acada84ee14c6b7a276af34379790d3b213c0))

## [1.0.0](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.17...v1.0.0) (2026-04-05)


### Features

* add proxy engine crash notification and localization support ([8a06fa6](https://github.com/relaycraft/relaycraft/commit/8a06fa64f6382fe19d94c2da1a5df79e6d20402a))
* add translation workflow and scripts for Chinese release notes ([21a6b65](https://github.com/relaycraft/relaycraft/commit/21a6b652543cb6a703a4e1761256407ff92bdb23))

## [1.0.0-rc.17](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.16...v1.0.0-rc.17) (2026-04-02)


### Features

* enhance plugin/theme installation feedback and UI navigation ([ee42480](https://github.com/relaycraft/relaycraft/commit/ee42480e68f2321e4fc683ed3d1c6bf8c79fc76b))
* finalize plugin api v1 capabilities ([aabba79](https://github.com/relaycraft/relaycraft/commit/aabba79f264c54fb10cad64128a39cfce71dcc74))

## [1.0.0-rc.16](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.15...v1.0.0-rc.16) (2026-04-01)


### Bug Fixes

* avoid updater file lock failures on windows ([bd8212b](https://github.com/relaycraft/relaycraft/commit/bd8212bca88a4142fe1ae000a3d34e2748632577))
* improve plugin/theme install UX and i18n ([d000258](https://github.com/relaycraft/relaycraft/commit/d0002580a249dc288c229856c7ea1847c1f39dfc))
* polish install flow and audit logs ([2ed56b0](https://github.com/relaycraft/relaycraft/commit/2ed56b07bb325476eec9f272f2e237f1c910619d))

## [1.0.0-rc.15](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.14...v1.0.0-rc.15) (2026-03-31)


### Features

* enhance rule management with conflict resolution and priority handling ([3b6f2ae](https://github.com/relaycraft/relaycraft/commit/3b6f2aeeab66c4908c6f215e70ca068babcf5947))

## [1.0.0-rc.14](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.13...v1.0.0-rc.14) (2026-03-30)


### Features

* add proxy status retrieval and enhance plugin creator metadata in UI ([29c24ce](https://github.com/relaycraft/relaycraft/commit/29c24cef9bb4f14dc5050f6c7c74efb946f740d8))
* enhance plugin development documentation with shared components, icons, and CSS isolation guidelines ([3341102](https://github.com/relaycraft/relaycraft/commit/3341102a5ea84e8fddc07568d2352367182b22b7))
* implement plugin context menu and storage functionality with HTTP request support ([0db377a](https://github.com/relaycraft/relaycraft/commit/0db377a9c15b4767ba88cba021561e78883fa427))


### Bug Fixes

* normalize floating element opacity and script logging under vibrancy ([69c4f78](https://github.com/relaycraft/relaycraft/commit/69c4f7812cbb7be5fa8a82f51f9f8d9aa6bd887b))

## [1.0.0-rc.13](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.12...v1.0.0-rc.13) (2026-03-26)


### Features

* enhance search_flows and replay_request tools with additional parameters and improved functionality ([5f6fd77](https://github.com/relaycraft/relaycraft/commit/5f6fd77f785ecd86199f1e9ef17310201d2a6d76))
* enhance WebSocket handling with new hooks and improved frame storage ([04ec5b6](https://github.com/relaycraft/relaycraft/commit/04ec5b61f7f5558dd19ed1305d6033ec2eb893c9))
* implement vibrancy-aware CSS overrides and adjust color variables for improved visual clarity ([b21405a](https://github.com/relaycraft/relaycraft/commit/b21405a4b8c0007fb511f1ba6eac105394b37d38))

## [1.0.0-rc.12](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.11...v1.0.0-rc.12) (2026-03-24)


### Features

* enhance splash screen design with new animations and improved theme variables ([eaa0826](https://github.com/relaycraft/relaycraft/commit/eaa08265ad33d2488108515793fc58a77c35b55e))
* implement deep search functionality for flow bodies and headers ([dcca5bd](https://github.com/relaycraft/relaycraft/commit/dcca5bd81b1fc10c99f03a51b0e84a30c05b176f))


### Bug Fixes

* prevent Windows auto-update file write failures by stopping proxy before install ([8ff6bda](https://github.com/relaycraft/relaycraft/commit/8ff6bda0878160bb9556a511d60a4b13f484f070))
* reduce window vibrancy flicker by debouncing update calls ([baa25bc](https://github.com/relaycraft/relaycraft/commit/baa25bc2f7a444f3af986e0602b38e42c056753b))
* trim whitespace from upstream proxy URL checks [#23](https://github.com/relaycraft/relaycraft/issues/23) ([c9ea052](https://github.com/relaycraft/relaycraft/commit/c9ea052fd94ee1aaf173ec7b9abe2ae336b414bb))

## [1.0.0-rc.11](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.10...v1.0.0-rc.11) (2026-03-18)


### Features

* enhance MCP Server with token management and rule metadata tracking ([9fac284](https://github.com/relaycraft/relaycraft/commit/9fac284fff2fb96f74506d23b9128592ec7bb474))

## [1.0.0-rc.10](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.9...v1.0.0-rc.10) (2026-03-12)


### Bug Fixes

* fix plugin JS execution blocked by production CSP ([4135ab0](https://github.com/relaycraft/relaycraft/commit/4135ab084e0a5e9af3c50a966a11ec6a8185d998))

## [1.0.0-rc.9](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.8...v1.0.0-rc.9) (2026-03-12)


### Features

* add MCP Server to expose traffic data to external tools ([8f46f55](https://github.com/relaycraft/relaycraft/commit/8f46f5512141f0e777e7bf33df25dc13590ea702))


### Bug Fixes

* correct flow timing calculation for receive and connection reuse ([0dfe6fb](https://github.com/relaycraft/relaycraft/commit/0dfe6fb18c759fd54ff6db0911ba78c2262bf4db))
* implement Linux-specific memory usage tracking with RssAnon ([f4f3a69](https://github.com/relaycraft/relaycraft/commit/f4f3a699f251847483c05de11c7e0e1576d5794f))
* patch path traversal, zip-bomb, and selectFlow race condition ([9f26459](https://github.com/relaycraft/relaycraft/commit/9f2645984d2c652cbb8c29ccf28ef17345d3d23e))

## [1.0.0-rc.8](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.7...v1.0.0-rc.8) (2026-03-06)


### Features

* enhance Linux UI/UX and packaging, refactor styles, and fix logger ([e804e02](https://github.com/relaycraft/relaycraft/commit/e804e0259a2137ed71b8d39f76aef62f1d341894))


### Bug Fixes

* remove obsolete commands and correct navigation targets ([4bbb8e7](https://github.com/relaycraft/relaycraft/commit/4bbb8e768aa1a119b948c74eb2cc09372a90e68b))


### Performance Improvements

* optimize flow processing and error handling ([bd6132d](https://github.com/relaycraft/relaycraft/commit/bd6132da4d43a79bc04ef41a71810565f41b4aa7))

## [1.0.0-rc.7](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.6...v1.0.0-rc.7) (2026-03-05)


### Features

* enforce strict CSP and formalize internal TLS bypass ([31267d8](https://github.com/relaycraft/relaycraft/commit/31267d843b41a6fe64246766f29883310292dc53))

## [1.0.0-rc.6](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.5...v1.0.0-rc.6) (2026-03-04)


### Features

* improve robustness for rule import and config initialization ([c9d0b87](https://github.com/relaycraft/relaycraft/commit/c9d0b873577d2821c5e96d907743f80308cb8dc1))
* truncate large responses to prevent UI freezing ([ed41ac1](https://github.com/relaycraft/relaycraft/commit/ed41ac11124f6e66c6cdd304764e9e467f190d4b))

## [1.0.0-rc.5](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.4...v1.0.0-rc.5) (2026-03-03)


### Performance Improvements

* optimize large .relay and .har file imports using ijson streaming and async background threads ([50ca4e8](https://github.com/relaycraft/relaycraft/commit/50ca4e849ba77456f0eb598cbfb3ae418ba2d788))

## [1.0.0-rc.4](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.3...v1.0.0-rc.4) (2026-03-01)


### Features

* add image preview support in request composer ([bd2f01d](https://github.com/relaycraft/relaycraft/commit/bd2f01d3dceacbf9f126f9215adbb7c9d42ebb97))
* enhance vibrancy effect and fix rendering issues ([ddeb2d8](https://github.com/relaycraft/relaycraft/commit/ddeb2d87b5737acb455842cb8223f5a50fba9ae7))

## [1.0.0-rc.3](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.2...v1.0.0-rc.3) (2026-02-27)


### Features

* implement cross-platform vibrancy support and refactor window logic ([406504e](https://github.com/relaycraft/relaycraft/commit/406504ef0e0f900397f8d172cada5873dcfe505f)), closes [#17](https://github.com/relaycraft/relaycraft/issues/17)

## [1.0.0-rc.2](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc.1...v1.0.0-rc.2) (2026-02-26)


### Bug Fixes

* bypass internal relay traffic overhead and standardize issue intake ([44b4368](https://github.com/relaycraft/relaycraft/commit/44b4368f56e53a5e8cb18ec74221aa698c7050da))
* harden import flow and engine script runtime ([3126a80](https://github.com/relaycraft/relaycraft/commit/3126a8064de292866d5b9b5cd4e9a93d1081f4b2))

## [1.0.0-rc.1](https://github.com/relaycraft/relaycraft/compare/v1.0.0-rc1...v1.0.0-rc.1) (2026-02-25)

> [!IMPORTANT]
> **🎉 版本格式升级：需手动更新**
> 由于本版本开始采用标准 SemVer 格式 (`v1.0.0-rc.1`)，目前处在 `v1.0.0-rc1` (不带点)的用户**无法**通过应用内自动更新。请前往 [GitHub Releases](https://github.com/relaycraft/relaycraft/releases) 页面手动下载最新安装包进行覆盖安装。

### Features

* display build date, optimize script hit icon and upstream status ([51cf8a4](https://github.com/relaycraft/relaycraft/commit/51cf8a4f69e9e0ad90be81ae10a469e41b08cd30))
* improve audit logging and system stability ([7f92520](https://github.com/relaycraft/relaycraft/commit/7f92520e67273443e64df8a57444853c221bf087))
* restructure settings UI and overhaul license management ([99599b0](https://github.com/relaycraft/relaycraft/commit/99599b0ea56227bf8cc4a74873b38985e145f8d3))


### Bug Fixes

* improve script logging and suppress windows asyncio errors ([fcfea1c](https://github.com/relaycraft/relaycraft/commit/fcfea1ce39149986181f7f3db8aa2b2756546d69))


### Performance Improvements

* optimize database persistence and add notification system ([c2a879b](https://github.com/relaycraft/relaycraft/commit/c2a879b56cd86e1f86b510a2fe0b486227f63bfc))

## 1.0.0-rc1 (2026-02-24)

### Features
* Initial Release Candidate for RelayCraft
