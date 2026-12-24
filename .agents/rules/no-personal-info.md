---
description: Never commit personal information, private URLs, or host/server details
alwaysApply: true
trigger: always
---

# No personal information in commits

This repository may be public or shared. Never write or commit real personal
data, personal URLs, or private infrastructure details into code, tests, docs,
or commit messages.

## Forbidden content

- **Real names & contact info**: real full/first/last names, personal or family
  email addresses, real phone numbers, street addresses, or home towns.
- **Personal URLs & handles**: personal LinkedIn (`linkedin.com/in/<real>`),
  Linktree, portfolio links, or personal GitHub usernames in source/test code.
- **Live user data**: never copy real Gmail messages, calendar invites,
  application confirmation IDs, real employer correspondence, or real resumes
  from `data/` into `tests/` or docs.
- **Private infrastructure**: never commit Tailscale IPs (`100.64.0.0/10`),
  LAN IPs, SSH aliases, server hostnames, SSH usernames, or local mount paths
  (`/mnt/...`, `/Users/<name>`, `/home/<name>`). Keep deploy targets in local
  git/SSH config.

## Required synthetic test fixtures

- Names: `Alex Rivera`, `Jane Doe`, `John Smith`.
- Emails & domains: RFC 2606 domains only (`@example.com`, `@example.org`,
  `*.example`, `*.example.edu`).
- Phone numbers: RFC/fictional `555-01xx` range only (e.g. `(555) 014-8920`).
- URLs: `linkedin.com/in/alexrivera`, `portfolio.example/alex`.
- Companies & req IDs: fictional names (`Acme Labs`, `Northstar Imaging Group`,
  `State University`, `APP-000101`).

## Mandatory pre-commit check

Before every `git commit`, run:

```bash
python3 .githooks/test_repo_security.py --staged
```

If any match is reported, replace it with a synthetic fixture before committing.
Never bypass `.githooks/pre-commit` with `--no-verify`.
