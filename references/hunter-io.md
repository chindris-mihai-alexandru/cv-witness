# Hunter.io lead lookup (optional)

`scripts/hunter_io.py` is a thin, read-only client for finding recruiter or
lead addresses at a company. It is optional: nothing in the CV workflow needs
it, and it never writes to a CV, a tracker or a public artifact.

## Setup

Use an environment variable for the current shell:

```sh
export HUNTER_API_KEY="your-key"
```

Or keep a private key file outside the repository:

```sh
mkdir -p ~/.cv-witness
printf '%s' "your-key" > ~/.cv-witness/hunter.key
chmod 600 ~/.cv-witness/hunter.key
```

`HUNTER_API_KEY` wins over `HUNTER_API_KEY_FILE`, which wins over the default
`~/.cv-witness/hunter.key`. A key file readable by group or others is rejected
with a `chmod 600` hint. The key is sent in the `X-API-KEY` header, never in the
URL, and every error path redacts it. Do not put a key in the repository, a CV,
a shell history line or a commit message.

Hunter also documents a `test-api-key` that validates parameters and returns
dummy data. Use it only to check wiring, never as evidence about a person.

## Commands

```sh
# Addresses published for a domain, optionally filtered.
python3 scripts/hunter_io.py domain-search example.com \
  --department hr --seniority senior --type personal --limit 10

# One person's most likely address.
python3 scripts/hunter_io.py email-finder example.com --first Alex --last Morgan

# Deliverability signals for one address.
python3 scripts/hunter_io.py verify person@example.com
```

Every command prints one JSON object. `error` is `null` on success;
`credits` reports `X-Credits-Used` / `X-Credits-Unit` when Hunter sends them.
Exit codes: `0` success, `1` API or network error, `2` usage or key
configuration error.

`domain-search` returns the domain, organization, email pattern, result count
and one record per address: value, personal/generic type, provenance,
confidence, name, position, department, seniority, LinkedIn URL and last
verification status. `email-finder` returns the address, confidence score,
position, company and verification status. `verify` returns the status,
result, score, disposable/webmail/accept-all flags, MX and SMTP checks, and the
number of sources (not the source pages themselves).

## Limits and privacy

- Calls send the domain, person name or email address to Hunter. Use them only
  for companies and people you may legitimately contact.
- Results are personal data. Keep output in private notes, never in this
  public repository, a public CV or an issue.
- A found address is a lead, not a confirmed contact. A verifier result is a
  deliverability signal, not consent, identity proof or permission to email.
- Credits and quotas are account-bound. Hunter documents rate limits per
  endpoint; the client reports `403` (rate limit) and `429` (usage limit)
  instead of retrying blindly.
- The script performs no writes, no bulk harvesting and no sequence sending.
  Respect Hunter's terms and applicable anti-spam law when you contact anyone.

API reference: <https://hunter.io/api-documentation/v2>.
