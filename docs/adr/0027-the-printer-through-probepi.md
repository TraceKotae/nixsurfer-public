# 27. The resident printer through probepi — by its routed address, not by mDNS

- Status: Accepted — decided by Daniel 2026-10-17, in manamesh's session #2 of its `probepi` goal
- Date: 2026-10-17
- Deciders: Daniel
- Amends: ADR-0017 (the HP is reached by its address over the mesh; its queue and its scanner no
  longer come from mDNS)

## Context

ADR-0017 found the HP OfficeJet Pro 9120e by mDNS: the queue was built over the address avahi
resolved and then pinned to the printer's `dnssd://` name, so it needed no fixed address — on the
premise that the tablet would join the printer's network. It never will. Since manamesh's LAN
rework the printers live on the house's smart-home Wi-Fi, a network that reaches nothing but the
internet, and the estate reaches them over the mesh through **probepi**, a Pi on that Wi-Fi that
routes to them (manamesh ADR-0093 and its amendment of 2026-10-17). mDNS does not cross the mesh, so
the `dnssd://` queue and airscan's discovery find nothing from here.

What the routed path gives, measured from probepi on 2026-10-17: the HP is reserved at
`192.168.31.7`; it prints over IPP over TLS on 631 and scans over eSCL over HTTPS on 443, under a
certificate of its own (`CN=HPID99FEB.lan`); manamesh's policy opens those two ports to this tablet
and nothing else on that network. Daniel asked for it *"as locked down as possible first"*.

## Decision

- **The queue names the routed address**: `ipps://192.168.31.7/ipp/print`, driverless (`-m
  everywhere`). `nixsurfer-printer` builds it when the printer answers and otherwise waits for the
  next boot — the mesh opens with the credential store, after login (ADR-0022), so at boot it often
  cannot — and moves an existing queue's address over, which is how the `dnssd://` queue from
  ADR-0017 becomes this one. It stays the default queue.
- **The scanner is a fixed airscan device**: `"HP OfficeJet Pro 9120e" =
  https://192.168.31.7/eSCL`. sane-airscan's own `airscan.conf` sets nothing (every line a
  comment), so a second package in `hardware.sane.extraBackends` supplies the file with that one
  line, and NixOS's `mkSaneConfig` links the later file. It is placed with `mkAfter`:
  `services.ipp-usb` adds sane-airscan to the same list after this machine's definition, so without
  it sane-airscan came last and its own file won — the first landing showed exactly that in the
  sane-config build log. Discovery stays on for the networks the tablet does join.
- Avahi stays: other printers on other networks are still found the ADR-0017 way.

## Consequences

- Printing and scanning work from wherever the tablet is on the mesh — home or away — and never
  from a network that reaches the printer only by mDNS.
- The printer's address is now load-bearing: it is a DHCP reservation in the house's controller
  (manamesh `control/lan`, "The printers"), and a move means this file and manamesh's route move
  together.
- Plain HTTP, raw printing (9100) and the printer's other ports stay shut from here by manamesh's
  policy; if HTTPS scanning ever fails, port 80 is Daniel's call there, not a change here alone.
- CUPS trusts the printer's own certificate on first use. A printer that makes a new one refuses
  the queue until the old one is removed from `/etc/cups/ssl/`.

## Alternatives considered

- **`hardware.printers.ensurePrinters`.** Still not: `lpadmin -m everywhere` must reach the printer,
  and here it cannot until the store opens — an activation would fail on every boot without the key.
- **An `airscan.d/` drop-in.** sane-airscan reads one, but `mkSaneConfig` links only the files at
  the top of each package's `etc/sane.d`, so a drop-in never reaches the config directory.
- **Plain `ipp://` and `http://…/eSCL`.** The smart-home Wi-Fi runs on one key every device there
  holds, and plain traffic on it is readable to whoever holds it; TLS where the printer offers it.

## Revision 2026-11-29 — CUPS keeps the HP's certificate only until it stops

The Consequences say CUPS trusts the printer's own certificate on first use, and that a printer that
makes a new one refuses the queue until the old one is removed from `/etc/cups/ssl/`. The first half
holds; the rest does not. Found in manamesh's session #24 of its `lan-topology-rework` goal: read in
CUPS 2.4.19's source (`scheduler/env.c`, `cups/tls-gnutls.c`, `backend/ipp.c`) and measured on
NixMain, which builds the same queue from the same NixOS module (its ADR 0009), on 2026-11-29.
On this machine, read the same day: the same CUPS build as NixMain's (one store path), cups.service
with `PrivateTmp=yes`, `TempDir /tmp` and `User cups` in `cups-files.conf`, a `client.conf` that sets
nothing, and `/etc/cups/ssl/` empty. No job had run since cups last started (2026-11-26), so there was
no copy here to read.

- **Where the copy lives.** The first job keeps the certificate the printer shows, but not in
  `/etc/cups/ssl/`: that is root's store, and it stays empty. The ipp backend runs as `cups`, cupsd
  hands it `HOME=/tmp` (its `TempDir`), and libcups keeps a non-root user's copy under
  `$HOME/.cups/ssl/`. So it is `/tmp/.cups/ssl/192.168.31.7.crt` in cups.service's private `/tmp`
  (`PrivateTmp=yes`), which systemd throws away whenever the service stops.
- **How long it holds.** Until cups next stops: every reboot at the latest. The first job after that
  trusts whatever certificate answers at `192.168.31.7`.
- **A new certificate.** While the copy is kept, a certificate that differs from it is refused
  (`cups-pki-invalid`: one that, like the HP's, names only `HPID99FEB.lan` does not pass as valid for
  the address the queue uses) and the queue stops. It stays stopped through restarts, since CUPS keeps that
  state in `printers.conf` and `nixsurfer-printer` leaves an existing queue's state alone. Once cups
  has restarted, resuming the queue (`cupsenable HP_OfficeJet_Pro_9120e`, or Resume in the printer
  settings) lets the job through and keeps the new certificate. Nothing is removed by hand. Read in
  the source, not fired.

One more line has aged: since 2026-10-18 the smart-home Wi-Fi gives each device a key of its own,
bound to its MAC (manamesh ADR-0004 #5), where the Alternatives above describe one key that every device
there held.

Daniel keeps it so, with no pin that outlives a restart (2026-11-29): *"lets keep it as is, so far i
have not had issues"*.
