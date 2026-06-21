# 8. NetBird friend-peer agent (identity owned in manamesh)

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

nixsurfer should reach estate services and be reachable by the admin over the mesh. But
the update engine must NOT depend on the mesh — `git pull` rides normal outbound HTTPS, so
updates work on any network.

## Decision

- Run the **NetBird agent** on nixsurfer as a **friend peer** (`frd_me_*`), uiless,
  reconnecting from `/var/lib/netbird`.
- **Mesh identity, policies, and setup keys live in manamesh's Terraform** (Daniel's
  domain). This repo only runs the agent; it never modifies manamesh.
- Enrollment is a one-time bootstrap: `netbird up --setup-key <key>` after first boot (or
  a setup key staged via `--extra-files`). One-off keys are spent at first use; a reinstall
  needs a fresh key (re-minted in manamesh).
- The update engine is mesh-independent; the mesh is for service access, admin SSH, and
  reading the journal/ledger.

## Consequences

- nixsurfer keeps its existing estate identity (it was already a `frd_me_laptop` peer as
  the Arch box); the NixOS install re-enrolls.
- A mesh outage never blocks updates (git pull is plain internet).

## Alternatives considered

- **Manage mesh identity in this repo.** Rejected: mesh-as-code is owned in manamesh;
  duplicating it here would fork the source of truth.
- **No mesh on the laptop.** Rejected: loses service access + admin reachability +
  remote journal/ledger visibility.
