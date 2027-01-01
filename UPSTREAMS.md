# Upstream repositories pinned as Git submodules

All entries below are public GitHub repositories. Their source is fetched separately by Git; this repository records exact commit pins and does not flatten or relicense third-party code.

| Upstream | Local path | Commit | License | Selection rationale |
|---|---|---|---|---|
| [Fire162/telegram-mcp](https://github.com/Fire162/telegram-mcp) | vendor/fire162-telegram-mcp | 1b09cc673a5bfd8616dd631751baeef18090e224 | MIT | Primary Telethon engine; 62 documented tools, MTProto bot control and Mini App WebView URL handling |
| [Telegram-mcp/telegram-mcp](https://github.com/Telegram-mcp/telegram-mcp) | vendor/telegram-mcp-org | 1b09cc673a5bfd8616dd631751baeef18090e224 | MIT | Same pinned source commit as Fire162; retained as the upstream project identity/mirror |
| [beautyfree/mcp-telegram](https://github.com/beautyfree/mcp-telegram) | vendor/beautyfree-mcp-telegram | f61b257a89b21a1f42a98bbefcbf7a24a83a53d8 | MIT | 100+ tools and browser-based local sign-in for real user accounts |
| [mcp-telegram/mcp-telegram](https://github.com/mcp-telegram/mcp-telegram) | vendor/overpod-mcp-telegram | a46cf51d32492244829f01cddfa9c2af2ea6a4b6 | MIT | Remote Streamable HTTP, OAuth 2.1 and per-user Telegram QR login; strongest hosted-auth reference |
| [rhkiswani/better-telegram-mcp](https://github.com/rhkiswani/better-telegram-mcp) | vendor/better-telegram-mcp | ce8d10e8866db1fc52efc1999a93f85358d7d133 | MIT | Dual Bot API/MTProto and browser OTP authentication patterns |
| [sdaveas/telegram-userbot](https://github.com/sdaveas/telegram-userbot) | vendor/telegram-userbot | efbab2d82b2963660def07e3f3c60b92bf8df141 | MIT | Event-driven personal-account operations |
| [telemcp/telemcp](https://github.com/telemcp/telemcp) | vendor/telemcp | 44fe64a93dae22b1c76dde1cf099a5bb5cd85920 | MIT | Clear phone/code/2FA login flow and local session handling |
| [tolmachov/mcp-telegram](https://github.com/tolmachov/mcp-telegram) | vendor/tolmachov-mcp-telegram | d32ed2ac6e1bfa32c2b97cb5544a3d520c2f6b87 | MIT | Remote HTTP, OAuth 2.1, QR login and account management reference |
| [pokkop280/mcp-telegram-local](https://github.com/pokkop280/mcp-telegram-local) | vendor/pokkop-mcp-telegram-local | 48954635f328a3760aa773b933020c1c80c14446 | MIT | Local web panel with QR and phone login; useful mobile onboarding pattern |
| [DaymaNKinG990/tma-test-framework](https://github.com/DaymaNKinG990/tma-test-framework) | vendor/tma-test-framework | 618c7c3a0247425268a83278cdfe6564b44c1a76 | No license declared | Mini App test automation reference only; not to be redistributed or copied without permission |
| [nguyenvanduocit/telegram-mcp](https://github.com/nguyenvanduocit/telegram-mcp) | vendor/nguyenvanduocit-telegram-mcp | b57f47d93ed1d3e05fe615db5640a05740aea043 | No license declared | Go-based user-account MCP with 59 tools, compound workflows, HTTP transport and MCP-driven phone/code/2FA login; reference only pending license review |
| [Deus-org/tma-devkit](https://github.com/Deus-org/tma-devkit) | vendor/tma-devkit | d79e5b1c8e8d6a0df803c22510a4b92ea0dfffbe | MIT | Mini App bridge emulator and 8 MCP debugging tools; development/testing only, not a real logged-in Telegram client |
| [microsoft/playwright-mcp](https://github.com/microsoft/playwright-mcp) | vendor/microsoft-playwright-mcp | 75f4181ec2bb2517c8483f28540f4d7805a589e8 | Apache-2.0 | Official Playwright MCP; persistent browser profiles and remote HTTP/SSE mode, candidate runtime for Telegram Web Mini Apps |

## License note

The DaymaNKinG990 TMA test framework and Nguyen Van Duoc Telegram MCP had no declared license at the inspected commits. They are pinned as reference submodules only and are not copied or redistributed. TMA DevKit is MIT licensed but emulates the Mini App bridge for development/testing; it is not a substitute for a real Telegram WebView session.

## Integration policy

- These repositories are not all interchangeable runtime servers. Several are alternative implementations with different languages, transports, and authentication models.
- Fire162 is the only imported runtime engine in the initial gateway. Other repositories are pinned source references and are not started against the same Telegram session.
- The gateway intentionally does not expose Fire162's arbitrary Python execution capability.
- Review upstream changes and license notices before changing any pinned commit.
