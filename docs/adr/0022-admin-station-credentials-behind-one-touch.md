# 22. nixsurfer becomes an admin station; one YubiKey touch opens its credentials

- Status: Accepted
- Date: 2026-09-20
- Deciders: Daniel
- Amends: ADR-0006 (its "the laptop decrypts nothing" premise), ADR-0010 (its "holds
  nothing worth protecting" premise, and the LAN reinstall path)

## Context

NixMain is the estate's admin machine and it dual-boots into Windows. While it is in
Windows the estate has no Linux admin seat on the mesh, and Windows is not trusted the way
the two NixOS machines are. The Surface is the obvious second seat: already a mesh peer,
always at hand, running NixOS. manamesh's goal `nixsurfer-admin-station` (opened
2026-09-16) promotes it; this ADR is the device half of that promotion.

An admin station logs into all eight boxes, edits manamesh's sops secrets, and merges to
the forge — and a forge merge deploys the estate, so its token is estate root.

Two decisions in this repo stand in the way, and both are *premises*, not mechanisms:

- **ADR-0006** chose no sops, because "the laptop decrypts nothing".
- **ADR-0010** chose no disk encryption, because the machine "holds nothing worth
  protecting" — a service consumer whose state simply re-enrolls.

The second premise is the one that actually breaks: an admin station holds things worth
protecting. The disk still stays unencrypted — that is Daniel's standing fleet-wide call
and a boot passphrase is still the wrong trade for a fleet that includes meglaptop — so
the promotion only holds if **the disk never holds anything that opens the estate**.

NixMain solved that same sentence a week earlier for a different reason (Windows can
attach and read its NixOS disk): zaneyos ADR-0006, one LUKS2 file opened by a YubiKey
touch and bind-mounted in place over the directories programs already use. The mechanism
ports even though the reason does not.

## Decision

**The YubiKey is the credential; the store is where credentials live.**

1. **This machine does not become a sops recipient.** manamesh's `.sops.yaml` is
   unchanged — its admin set stays NixMain's host key, the two YubiKeys and the offline
   break-glass key. Decryption here goes through the PIV slots on the key Daniel carries. `~/.config/sops/age/keys.txt` names those slots; it
   is a pointer, not a secret, and stays on the plain disk so sops works the moment the
   key is plugged in.

2. **The secret tools are declared here:** `services.pcscd` plus `sops`, `age`,
   `age-plugin-yubikey` and `yubikey-manager`. manamesh's README runs sops from that
   repo's devShell because the plugin is not on NixMain's PATH; an admin station that can
   only edit secrets from inside one repo's devShell is a worse tool, so the plugin is
   declared system-wide here. The devShell keeps working either way.

3. **One credential store, opened by a touch** — zaneyos ADR-0006's mechanism, re-derived
   rather than copied (ADR-0001). A LUKS2 file at `/var/lib/nixsurfer-store.img`, enrolled
   to **both** YubiKeys' FIDO2 side with user-presence, opened after
   login by `nixsurfer-unlock` and bind-mounted **in place** over four directories —
   `~/.ssh`, `~/.config/glab-cli`, `~/.config/gh` and `/var/lib/netbird-mesh` (`~/.config/gh`
   joined 2026-09-21 with the GitHub CLI: its token can merge to `main` here and in
   meglaptop, and a merge there is a deploy — glab's kind of credential). The Nextcloud app password is
   not bound: `/etc/nixsurfer` also holds `daniel-pw`, the hash PAM reads AT login, and the
   update engine's deploy keys — both needed before the store can open — so the password
   moved INTO the store and the account points at it there, the way NixMain did it.
   Every plain-disk mountpoint is an empty, immutable directory (`chattr +i`, root 0755 —
   0755 because `nixsurfer-unlock` runs as `daniel` and refuses a mountpoint it cannot
   list), so a program writing there while the store is closed fails
   instead of leaving a credential on the plain disk. The recovery key lives only in
   manamesh as `secrets/nixsurfer-store.yaml`, readable by both YubiKeys and the
   break-glass paper.

4. **The admin SSH key is an ordinary ed25519 key that lives in the store.** No
   `ed25519-sk`: the gate is the one touch that opens the store, not a touch per login,
   and the key is useless to anyone who takes the Surface without also taking the
   YubiKey. This supersedes the 2026-09-16 shape (an sk key with `no-touch-required`),
   which was designed before the store existed; it also keeps the FIDO2 applet alone,
   whose PIN guards Daniel's browser passkeys and which nothing here needs.

5. **No mesh before the touch.** `netbird-mesh` leaves boot and requires its bind mount.
   That is the accepted cost: with no key plugged in the tablet has no mesh, no Nextcloud
   and no exit node. It also means the client can never start on an empty directory and
   mint a fresh identity onto the plain disk. The update engine is unaffected — ADR-0003
   keeps it mesh-independent, pulling github over plain HTTPS — but ADR-0020's estate nix
   cache is mesh-only, so an un-touched machine builds locally, which is exactly what that
   ADR's `fallback = true` is for.

6. **`/tmp` is a tmpfs**, and `tmp.mount` is wanted by `local-fs.target`. Without that
   second line NixOS never pulls /tmp in early — upstream's `local-fs.target.wants` link
   is dropped — and sops edits and agent sessions land on the plain disk underneath
   (zaneyos ADR-0006's measured trap — re-measured here 2026-09-20: without the line,
   `local-fs.target.wants/` builds empty). Nix's build scratch does NOT follow: with the
   store closed there is no mesh and so no estate cache (ADR-0020), and the Surface kernel
   compiles locally (ADR-0005) — a 3.8 GiB tmpfs is the wrong place for it, so
   `nix.settings.build-dir = "/var/lib/nix-build"`, created by a tmpfiles rule. Build scratch
   is not a credential. ⚠ The obvious value, `/var/tmp`, is wrong and the first cut used it:
   an explicitly-set build-dir is validated and the check walks ANCESTORS, so `/var/tmp`
   (1777) and every path under it are refused, breaking every build that has to run a
   builder. It must also live in `nix.conf` rather than as TMPDIR on the daemon, because
   root bypasses the daemon and builds in-process — and root is who the update engine
   builds as. Measured 2026-09-20, one variable at a time.

7. **sshd answers only on the mesh, and only to keys:** `openFirewall = false` with :22
   opened on `wt0` alone, and `KbdInteractiveAuthentication = false`, which the five
   standalone estate boxes already set. Key-only auth is unchanged (ADR-0006).

8. **Claude Code's auto-memory is off.** manamesh's working agreements refuse it on
   purpose — "the repo is the only memory" — and this machine now runs sessions against
   that repo. The policy tier (`/etc/claude-code/managed-settings.json`, which this repo
   already owns) is the one place a `/config` edit cannot quietly undo it.

9. **Left out deliberately: KWallet.** glab keeps its token in plain YAML, so the wallet
   is not in the credential path at all. Putting it behind the touch would mean either
   NixMain's keyring-restart dance or a KWallet→gnome-keyring migration; that is its own
   change, and Daniel has not blocked it. gh (2026-09-21) would pick the wallet by default —
   the Secret Service on this machine IS KWallet — so it logs in with `--insecure-storage`,
   which keeps its token a plain file inside the store.

## Consequences

- **ADR-0006's mechanism survives; its premise does not.** This repo still declares no
  sops-nix, still has no secret of its own, and still stages its own bootstrap material
  with `--extra-files`. What changed is that a *user* on this machine now decrypts
  *another repo's* files with a hardware key.
- **ADR-0010's premise is retired and its decision survives on a repaired one.** The
  machine now holds admin reach; it still holds no admin *secret*, because the store holds
  them and the token opens the store. No LUKS on the system disk, as before.
- **A lost or stolen Surface costs a revocation, not a re-key:** remove its peer, drop its
  SSH public key from `modules/base.nix` and the five box repos, rotate two forge tokens,
  and revoke gh's GitHub token (since 2026-09-21).
  No manamesh secret is re-keyed, because none was ever readable here.
- **Losing both YubiKeys is manamesh's break-glass problem** (its ADR-0009), not this
  repo's — plus this store's own recovery key, which lives there too.
- **The reinstall path changes.** ADR-0010 and the README drive `nixos-anywhere` from
  NixMain over a LAN dongle; an sshd closed to the LAN ends that. Reinstall comes over the
  mesh, or from a live USB with the disk in hand.
- **Every boot now has a step.** No mesh, no SSH, no glab until the touch — and anything
  that must work without the key has to stay outside the store.

## Alternatives considered

- **Keep the tokens in KWallet** (the goal's 2026-09-16 shape). Rejected 2026-09-20: it is
  a disk-resident store unlocked by a typed password, and this machine's login does not
  even unlock it (no kwallet line in `/etc/pam.d/gdm-password`), so it would add a password
  without moving the secret onto the key.
- **An age file opened into `$XDG_RUNTIME_DIR` with `GLAB_CONFIG_DIR`.** Rejected in
  favour of the store: it solves one credential where the store solves all of them, and it
  would have been a second mechanism beside NixMain's.
- **Make nixsurfer a sops recipient of its own.** Rejected: that puts an estate-opening
  key on an unencrypted disk — the exact thing this ADR exists to prevent — and it would
  mean re-keying every manamesh secret for a device that can be lost.
- **LUKS on the system disk, or Secure Boot + TPM2 (ADR-0012).** Still deferred: the
  credentials that matter now live on a token that leaves with Daniel, which is the
  cheaper answer to the same threat. A machine encrypted at rest would make the store
  redundant; nothing here blocks that later.
- **An `ed25519-sk` SSH key instead of a key in the store.** Rejected with the store: it
  gates SSH on the FIDO2 applet (and its PIN at creation), gives every box an
  `authorized_keys` option to carry, and still leaves glab's token in the clear.
