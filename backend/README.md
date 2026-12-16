# CRM backend: one PostgreSQL application

The only backend is **`app.main:create_app --factory` on port 8000**.
The core application pipeline lives in `app/main.py`. All runtime storage uses
PostgreSQL and all HTTP endpoints use `/api/v1`.

Docker runs PostgreSQL/Redis; Python and Next.js run locally from source.
See [local infrastructure setup](../docs/DOCKER-SETUP.md).

## Start and migrate

From the project root:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Invoke-LocalBackend.ps1 -Action Migrate
```

Start the local API from `backend` with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe ..\scripts\Invoke-LocalBackend.py run
```

For automatic reload during development, run from `backend`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --loop app.core.event_loop:selector_event_loop --reload
```

Set `DATABASE_URL` to the restricted business role (`crm_api`) and
`AUTH_DATABASE_URL` to the restricted identity role (`crm_auth`). Both must target
the same PostgreSQL database/host/port with different users. Never run the API as
`postgres`, the schema owner or an identity inheriting schema ownership.
See [.env.example](.env.example) for supported settings.

On Windows, the launcher uses the selector event loop required by Psycopg async.
It configures local database roles from the Docker secret and does not auto-reload;
restart it after changing backend code. `run` starts the background worker unless
`--no-worker` is supplied. With a marketplace private key it also runs connector
sync; without one it still runs the email outbox consumer. Production requires
HTTPS origins and PostgreSQL `sslmode=verify-full`.

The worker consumes the high-priority email outbox independently of marketplace
sync. In production, deploy a separate service using
`backend/railway.worker.json`, with `DATABASE_URL` set to the restricted
`crm_worker` role and the same SMTP/Brevo/Resend settings used by the API. Do not
provide marketplace private keys to the email-only worker.

Session heartbeats are queued in browser IndexedDB until the API acknowledges them.
The API stores each heartbeat receipt and its activity updates in one tenant-scoped
transaction, making retries idempotent. Acknowledgment means the event is committed;
no server can recover an event that never reached the API if the browser/device also
loses its local queue. Heartbeat active time remains capped and is not inferred for
unverified offline periods.

## Core request pipeline

1. `app/main.py` starts one `ProcessResources` manager per application process. It owns the bounded business and identity database engines, a reusable bounded `httpx` client, and an optional Redis pool.
2. `UnitOfWork` owns one tenant-scoped transaction/connection per request or job. Repositories share that connection and never commit independently; normal exit commits and exceptions roll back.
3. Shared middleware disables response caching, adds an `X-Request-ID` correlation value, records safe request latency, and sanitizes validation/database errors.
4. Identity routes authenticate the opaque HttpOnly session cookie, active membership
   and organization, session expiry and current effective permissions.
5. Authenticated writes validate browser Origin and `X-CSRF-Token`.
6. Business requests set transaction-local organization/membership context. Tenant
   RLS and composite foreign keys isolate organizations.
7. Lead requests re-check effective access under a shared organization lock;
   administrative access mutations use the exclusive lock. The same lead scope
   predicate is used for lists, detail, edits, archive/restore and dashboard counts.
8. Audit records and optimistic row versions make changes traceable and prevent
   stale edits overwriting newer data.

Redis failures are degraded to cache misses or coordination unavailability and do
not make PostgreSQL CRUD unavailable. The database remains authoritative for leads,
assignments, permissions and marketplace sync state. Redis starts from the existing
`.docker-secrets/redis_password` in local development; production may provide a
secret-backed `REDIS_URL`.

Default resource bounds are database pool 6 with 30-minute recycling, identity pool
2, HTTP pool 20, Redis pool 12, 8 marketplace tasks per worker process and at most 2
concurrent marketplace tasks per organization. API flood controls default to 120
requests per client per minute, 100 in-flight requests per process, 10,000 local
fallback buckets and a 1 MiB request-body limit. Redis coordinates the per-client
counter across API processes when available; the bounded local limiter keeps the API
usable during a Redis outage, while existing authentication throttles retain their
PostgreSQL source of truth.

`X-Forwarded-For` is ignored unless the direct peer is inside
`TRUSTED_PROXY_NETWORKS`. Configure this with the exact proxy/load-balancer CIDRs in
production; never trust all addresses. Tune flood controls with
`API_REQUESTS_PER_MINUTE`, `API_RATE_LIMIT_BUCKETS`,
`API_MAX_INFLIGHT_REQUESTS`, `API_MAX_REQUEST_BYTES` and the appropriate
`TRUSTED_PROXY_NETWORKS` value only after load testing normal traffic. Production
must still place the API behind a TLS reverse proxy/CDN/WAF with connection limits,
L3/L4 DDoS absorption, slow-request/header limits, bot controls and alerts. The FastAPI
limits protect application work but cannot absorb a volumetric network attack.

Tune the corresponding
`DB_POOL_SIZE`, `DB_POOL_RECYCLE_SECONDS`, `HTTP_MAX_CONNECTIONS`,
`REDIS_MAX_CONNECTIONS`, `MARKETPLACE_WORKER_CONCURRENCY` and
`MARKETPLACE_ORG_CONCURRENCY` settings only after checking PostgreSQL's connection
budget and expected workload. The worker uses `FOR UPDATE SKIP LOCKED`, leases,
credential-rate coordination and database uniqueness rather than Redis as its queue.

## Modules and migrations

| Location                                      | Responsibility                                                                                               |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `app/main.py`                                 | Single app factory, lifecycle, middleware, errors, routers and health                                        |
| `app/core/settings.py`                        | Validated settings, connection URLs and browser origins                                                      |
| `app/core/database.py`                        | Bounded engines, tenant transactions and role/schema readiness                                               |
| `app/core/resources.py`                       | Process-owned database/HTTP/Redis lifecycle and Redis degradation                                            |
| `app/core/unit_of_work.py`                    | Request/job transaction boundary shared by repositories                                                      |
| `app/modules/identity/`                       | Passwords, sessions, onboarding, invitations, roles and membership access                                    |
| `app/modules/leads/`                          | Scoped lead routes; `repository.py` and `service.py` own lead read persistence and application orchestration |
| `migrations/versions/0001_foundation.py`      | Organizations, users, memberships, settings/statuses and tenant invariants                                   |
| `migrations/versions/0002_identity.py`        | Permissions, roles, overrides, sessions/invitations, audit and throttling                                    |
| `migrations/versions/0003_leads.py`           | PostgreSQL leads, teams, indexes and tenant policies                                                         |
| `migrations/versions/0004_role_hierarchy.py`  | Tenant-bound reporting roles and membership landing preferences                                              |
| `migrations/versions/0005_marketplace.py`     | Encrypted marketplace accounts, sync runs and rate limits                                                    |
| `migrations/versions/0006_database_grants.py` | Least-privilege table grants for `crm_api`, `crm_auth` and `crm_worker`                                      |
| `migrations/versions/0037_work_time_and_notifications.py` | Organization schedules, idempotent heartbeat receipts and tenant-scoped email outbox |
| `app/modules/marketplace/`                    | Provider catalog, encrypted account setup, lifecycle APIs and IndiaMART worker                               |

Readiness expects the current Alembic head and checks the configured runtime role. Migrations do not
run during API startup. Use the migration helper rather than applying the full
[reference design SQL](../docs/database-schema.sql) on an Alembic-managed database.

## API endpoints

Development API docs: http://localhost:8000/api/v1/docs.
All paths below are relative to `/api/v1`.

Routes are grouped by business responsibility in both source code and Swagger.
Different methods for the same resource stay in the same router; they invoke the
existing business services rather than duplicating authentication or access logic.

| Swagger group           | Route file                               | Use case                                                                                     |
| ----------------------- | ---------------------------------------- | -------------------------------------------------------------------------------------------- |
| Authentication          | `app/modules/identity/authentication.py` | Login, invitation acceptance, current identity, session refresh/logout                       |
| Organizations           | `app/modules/identity/organizations.py`  | Onboarding and GET/PUT organization profile                                                  |
| Roles and permissions   | `app/modules/identity/role_routes.py`    | Permission catalog and GET/POST/PUT role administration                                      |
| Members and invitations | `app/modules/identity/memberships.py`    | Membership access updates and invitation issuance                                            |
| Platform administration | `app/modules/identity/platform.py`       | Separate operator login, subscriptions, access controls, password resets and audit           |
| Leads                   | `app/modules/leads/routes.py`            | Lead lists/options, creation, detail/update and archive/restore                              |
| Follow-ups              | `app/modules/leads/follow_ups.py`        | Scoped queue, task history, completion, rescheduling and cancellation                        |
| Lead activities         | `app/modules/leads/activities.py`        | Permission-scoped response activity timeline and logging                                     |
| Website intake          | `app/modules/leads/intake.py`            | Revocable server credentials and idempotent lead submissions                                 |
| Assignment rules        | `app/modules/leads/assignment_rules.py`  | Source-to-team routing configuration and preview                                             |
| Teams                   | `app/modules/leads/teams.py`             | GET/POST/PUT team management                                                                 |
| Dashboard               | `app/modules/leads/dashboard.py`         | Scoped dashboard statistics and recent leads                                                 |
| Marketplace             | `app/modules/marketplace/routes.py`      | Catalog/accounts, credential replacement, test/sync, activation/pause/retirement and history |
| Health                  | `app/main.py`                            | Liveness and readiness probes                                                                |

`app/modules/identity/routes.py` only assembles identity routers under `/api/v1`.
`app/modules/identity/dependencies.py` shares the authenticated principal,
Origin/CSRF checks, session cookies and public throttling.
`app/modules/leads/queries.py` shares tenant access locking, visibility predicates
and PII-safe projections between leads, teams and dashboard.
Organization profile validation now belongs to `app/modules/identity/schemas.py`.
MFA is not implemented.

### Authentication

| Method | Path                                                                   | Purpose                                        |
| ------ | ---------------------------------------------------------------------- | ---------------------------------------------- |
| POST   | `/auth/login`, `/auth/accept-invite`                                   | Establish a membership-bound session           |
| POST   | `/auth/email-verification/request`, `/auth/email-verification/confirm` | Verify a new account's email                   |
| POST   | `/auth/password-reset/request`, `/auth/password-reset/confirm`         | Request and use a password reset code          |
| GET    | `/auth/me`                                                             | Effective identity, permissions and lead scope |
| POST   | `/auth/refresh`, `/auth/logout`, `/auth/session/activity`               | Rotate token, revoke session or persist activity |

### Organizations

| Method   | Path                     | Purpose                                 |
| -------- | ------------------------ | --------------------------------------- |
| POST     | `/organizations/onboard` | Create organization and protected Owner |
| GET, PUT | `/organizations/me`      | Read/update organization profile        |
| GET, PUT | `/organizations/work-schedule` | Read/update weekly working days and hours; updates require `settings.manage` |

### Roles and permissions

| Method    | Path               | Purpose                        |
| --------- | ------------------ | ------------------------------ |
| GET       | `/permissions`     | Permission catalog             |
| GET, POST | `/roles`           | List/create custom roles       |
| PUT       | `/roles/{role_id}` | Replace role permissions/scope |

### Members and invitations

| Method | Path                           | Purpose                                                                               |
| ------ | ------------------------------ | ------------------------------------------------------------------------------------- |
| GET    | `/memberships`                 | List organization members with login emails, roles and direct overrides               |
| PUT    | `/memberships/{membership_id}` | Update display name, roles, overrides, visibility, landing page, status or Owner flag |
| DELETE | `/memberships/{membership_id}` | Soft-disable membership and revoke sessions, preserving grants and history            |
| POST   | `/invitations`                 | Issue/reissue a 48-hour invitation                                                    |

Login emails remain read-only shared identities. Membership listing uses the
restricted identity pool to join emails only to tenant-filtered memberships;
the business pool gains no access to global identities. All membership writes
require `users.manage`, enforce the grant ceiling and protect the final active Owner.
Lead assignment requires `leads.assign` alongside applicable create/edit permissions
and existing visibility constraints.

### Platform administration

Platform operators have identities separate from organization memberships and
use a dedicated HttpOnly session cookie, CSRF token and rate-limited login. There
is no public operator registration endpoint. Support operators can inspect
organizations, subscription state, user lists and the platform audit log. Only
administrators can change subscriptions/access, revoke or restore memberships,
or generate a one-time temporary password.

| Method   | Path                                                                                | Purpose                                                                                       |
| -------- | ----------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| POST     | `/platform/login`, `/platform/logout`                                               | Establish/revoke a platform session                                                           |
| GET      | `/platform/me`                                                                      | Current platform operator and access level                                                    |
| GET      | `/platform/organizations`                                                           | Search and cursor-page organizations                                                          |
| GET, PUT | `/platform/organizations/{organization_id}`                                         | Inspect organization or change lifecycle, plan, dates, export window and user limit           |
| GET      | `/platform/organizations/{organization_id}/users`                                   | Search and cursor-page tenant memberships                                                     |
| PUT      | `/platform/organizations/{organization_id}/users/{membership_id}`                   | Confirm by exact email, then disable or restore membership                                    |
| POST     | `/platform/organizations/{organization_id}/users/{membership_id}/generate-password` | Confirm by exact email; return a one-time password, force change and revoke sessions globally |
| GET      | `/platform/audit`                                                                   | Browse platform audit history by organization                                                 |

Suspended/closed organizations lose sessions immediately. An expired
subscription is blocked unless `export_access_until` is in the future; during
that window authenticated reads and existing exports remain available, while
changes, invitations, website intake and marketplace ingestion are blocked. The
user cap counts active and invited memberships. Passwords are never readable or
emailed; operators share generated credentials through a secure channel, and
users must change them before other organization API requests.

Use the dedicated `crm_platform_provisioner` database role for the out-of-band
bootstrap command; never use the application runtime role. See
[local operator bootstrap](../docs/DOCKER-SETUP.md#platform-operator-bootstrap).

### Leads

| Method    | Path                                                   | Purpose                            |
| --------- | ------------------------------------------------------ | ---------------------------------- |
| GET, POST | `/leads`                                               | Filter/list or create scoped leads |
| GET       | `/leads/options`, `/leads/assignees`                   | Statuses and assignment choices    |
| GET, PUT  | `/leads/{lead_id}`                                     | Detail or versioned replacement    |
| GET       | `/leads/{lead_id}/export?format=pdf\|xlsx`              | Download a visible lead with `leads.download` |
| POST      | `/leads/{lead_id}/archive`, `/leads/{lead_id}/restore` | Versioned lifecycle actions        |

### Teams

| Method    | Path               | Purpose                                |
| --------- | ------------------ | -------------------------------------- |
| GET, POST | `/teams`           | List teams or Owner-only creation      |
| PUT       | `/teams/{team_id}` | Owner-only team/membership replacement |

In Workspace setup, a settings manager can restrict sections of the organization
lead form to selected teams. An empty team selection makes a section available
to all teams; Lead details remains shared. Publish the form to activate changes.
Team members see their team's sections; owners and settings managers can manage
the form. Dedicated team forms remain a separate option.
Publish a dedicated team form before activating it. Multiple teams can have
their dedicated forms active simultaneously; each team uses its own active form
or falls back to the organization form, not both at once.

### Dashboard and health

| Method | Path                            | Purpose                                                  |
| ------ | ------------------------------- | -------------------------------------------------------- |
| GET    | `/dashboard`                    | Scoped counts, status/source breakdowns and recent leads |
| GET    | `/health/live`, `/health/ready` | Liveness and schema/role/database readiness              |

### Shared request contracts

List APIs use keyset pagination: `limit` is bounded to 100 and
`after=<next_cursor>` retrieves the next page. Lead lists accept `sort_by` and
`sort_dir=asc|desc` (default: `received_at` descending). Sorting applies to the
entire filtered result, uses the lead ID as a tie-breaker, and puts empty values
last. Active custom fields use `sort_by=custom:<field_key>`; contact and custom
fields require `leads.pii.view`. Cursors are tied to the selected sort and must
be restarted when it changes. Concurrent edits can move records between pages.
Lead filters include `q`, `status_id`, `source`, `tag`, `assignee`, `start`, `end`
and `archived`. Search uses indexed whole words in name/company/product/city,
not contact fields. Date filters use UTC and the end date is inclusive.
Dashboard "today" uses the organization's IANA timezone.

Lead edits and archive/restore require the current `row_version`; stale writes
return 409. Updates are full replacement of editable fields. Contact fields are
preserved for callers lacking `leads.pii.view` and are not returned to them.
Enquiry/custom fields are also redacted because they can contain contact data.
Individual PDF/Excel downloads require `leads.download` and `leads.view`, respect
lead visibility and `leads.pii.view`, and are independent of bulk `leads.export`.
Existing non-owner roles must be explicitly granted the new permission.

## Identity and scope rules

- Configure SMTP before onboarding new users: set `SMTP_HOST`, `SMTP_PORT` (default
  587), `SMTP_FROM`, and, when needed, `SMTP_USERNAME` and `SMTP_PASSWORD` in the
  backend environment or its ignored `.env` file. Port 465 uses implicit TLS;
  other ports use STARTTLS. Both validate the server certificate. For Gmail use
  `smtp.gmail.com`, your full Gmail address and a Google app password rather than
  your regular sign-in password. Use a provider-approved sender; do not commit
  SMTP credentials. Restart the backend after configuration.
- Run migrations before enabling the updated backend. Existing identities with
  passwords are grandfathered as verified; new identities must verify their email
  before using the workspace. Codes expire after ten minutes, allow five incorrect
  attempts, and can be reissued. A successful password reset revokes active CRM
  sessions across all organizations. Platform operator login is separate.
- Owners always receive all permissions and all-organization scope. An active
  organization cannot lose its final active Owner.
- Non-Owner permissions combine active roles; direct deny wins over role grants.
  Membership visibility overrides replace role scope.
- Own scope includes assigned leads and caller-created unassigned leads.
  Team scope also includes leads explicitly assigned to the caller's active teams.
  All scope includes the organization's leads. Explicit individual sharing is pending.
- Delegated administrators cannot grant beyond their own access or modify Owners.
  Disabling a membership revokes its sessions; other organization memberships remain independent.
- Login/onboarding/invitation acceptance set `crm_session` (HttpOnly) and `crm_csrf`.
  Preserve cookies and send `X-CSRF-Token` on protected writes, including logout/refresh.
  Default origins allow localhost/127.0.0.1 on ports 3000 and 8000.
- Sessions expire after a fixed 12 hours by default (`SESSION_HOURS`, 1-24). Refresh
  rotates the token without extending expiry; replay revokes the session.
- Invitations return a private token for manual delivery. Owners can recover new
  tokens from the Users page until the invitation expires, is revoked, or is
  accepted with a password. Older hash-only tokens still work but must be reissued
  if lost. Existing users must verify their current password. Invited memberships
  cannot be manually activated.
- Set a stable `INVITATION_TOKEN_KEY` (a random secret of at least 32 characters)
  across API instances. If unset, the identity database password is used. Changing
  the key does not invalidate already shared tokens, but prevents their recovery.
- Owners and members can edit their own workspace display name, phone, and job
  title in My account. Phone and job title are optional; the sign-in email is read-only.
- Passwords use Argon2id and bounded hashing concurrency. Database-backed throttling
  limits onboarding/authentication/login attempts; socket IPs are used, not forwarded headers.

## Validation and remaining work

`httpx` is a development-only API test dependency. `python-dotenv` is supplied
transitively by `pydantic-settings` and `uvicorn[standard]` for supported configuration
loading; it is not a separately declared application dependency.

```powershell
# From project root: real PostgreSQL tests, no browser installation
.\backend\.venv\Scripts\python.exe .\scripts\Run-PostgresTests.py

# From backend: unit tests plus opt-in PostgreSQL tests
.\.venv\Scripts\python.exe -m pytest -q
```

The isolated runner uses local infrastructure secrets, creates a uniquely named
test database and removes only that database afterward. Do not set test URLs to
your working `leadberry` database. No automated browser installation is required.

MFA, provider workers/encrypted credentials,
reports/exports, custom field definitions and measured large-data load capacity
are not implemented. Enabling `require_mfa` fails closed on authentication and
invitation acceptance; it does not provide an MFA flow. Validate backup/restore,
deployment security and realistic concurrent load before production.
