# 2. Standalone per-machine config repos

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

The fleet is two machines (for now): `nixsurfer` (Daniel's Surface, this repo) and
`meglaptop` (mum's, to be built later once nixsurfer is proven). They have different
users, different trust, and — for mum — must never ride Daniel's churn or share his
secrets. The estate's servers live in the `manamesh` monorepo.

## Decision

**Each machine is its own private config repo.** `nixsurfer` here; `meglaptop` later as a
separate repo. They are **not** a monorepo, **not** shared with each other, and **not**
hosts inside manamesh. Each repo is self-contained: its own flake, disk layout, update
engine, and bootstrap.

They **reuse** two estate-level things owned by manamesh, without copying or modifying it:
- the **NetBird mesh identity** (each laptop is a `frd_me_*` friend peer managed in
  manamesh's Terraform — see ADR-0008);
- the **ADR/commit conventions** (ADR-0001).

The one shared artifact is the **`fleet-logs`** repo (logs only, per-host folders —
ADR-0007); config is never shared.

## Consequences

- Clean blast radius: a change to nixsurfer cannot affect meglaptop or the servers;
  mum never inherits Daniel's config or secrets.
- Some scaffolding (the update engine, disko shape, hardening) is duplicated per repo.
  Accepted — the engine is small (ADR-0003). If duplication ever bites, a shared
  "commons" flake input can be extracted later; not worth it for two machines.
- Bringing up meglaptop = copy this repo's pattern, swap hostname/hardware/disk-id, and
  point it at mum's own repo + the shared `fleet-logs`.

## Alternatives considered

- **One monorepo for both laptops.** Rejected by the "never shared" requirement — keeps
  each machine's history, secrets, and lifecycle independent.
- **Laptops as manamesh hosts.** Rejected (ADR-0001): couples mum's machine to the server
  estate and its always-on mechanisms.
- **Shared-core flake consumed by thin per-machine repos.** Deferred: more structure than
  two machines need; revisit if/when duplication actually hurts.
