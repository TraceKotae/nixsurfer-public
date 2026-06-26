# 17. Printing & scanning: driverless, network-first

- Status: Accepted
- Date: 2026-06-26
- Deciders: Daniel

## Context

The tablet needs working printing and scanning for the user. The target printer is a network device
(currently on a different LAN; nixsurfer will move to it later), and the user is non-technical — so the
setup must be zero-config: discover and use the printer/scanner with no per-device driver fiddling, and
keep working when the tablet changes networks. nixmain (`~/zaneyos`) already solves this in the estate
with a driverless stack, so we re-derive its mechanism (ADR-0001).

## Decision

- **Driverless printing**: CUPS (`services.printing`) + Avahi mDNS (`services.avahi` + `nssmdns4` +
  `openFirewall`) auto-discover IPP-Everywhere / AirPrint printers on whatever LAN the tablet is on —
  network-agnostic, so moving to the printer's network needs no config change. `services.ipp-usb` covers
  the driverless USB-IPP case too. **No vendor drivers shipped yet**; the right one
  (`services.printing.drivers`) is added once the printer model is known, *if* driverless falls short.
- **Driverless scanning**: SANE (`hardware.sane`) + `sane-airscan` for eSCL/WSD, with the built-in `escl`
  backend disabled (`disabledDefaultBackends`) so airscan owns eSCL and scanners aren't listed twice.
- **KDE GUI**: `kdePackages.print-manager` (System Settings → Printers + the print-queue applet — KDE
  needs this; nixmain's Hyprland doesn't) and **`kdePackages.skanpage`** for scanning — the KDE-native
  Kirigami app (touch-friendly, multipage PDF, OCR), matching the Plasma/touch identity. The user joins
  `lp` + `scanner`.

## Consequences

- Once on the printer's LAN, the printer/scanner appear automatically; the user adds the printer in
  System Settings (or it is already discovered) and scans from skanpage. Nothing to reconfigure when
  the tablet changes networks.
- Avahi opens UDP 5353 (mDNS) inbound — LAN-scoped, low risk. CUPS keeps its queue on localhost (it is
  not a network print server). Consistent with the device's posture (ADR-0006/0010).
- **Validated on the printer LAN**: the resident printer is an HP OfficeJet Pro 9120e — fully driverless
  (URF/PCLm/AirPrint); scanning confirmed via skanpage. It's declared as the default queue so apps list it
  (they show only permanent queues, not CUPS's transient DNS-SD discovery — the "Save to PDF only" symptom).
- **nss-mdns gap → a oneshot, not `ensurePrinters`**: `getent`/CUPS can't resolve `.local` on the host
  (`nsncd` doesn't reach `nss-mdns`; avahi resolves it directly). `hardware.printers.ensurePrinters` runs
  `lpadmin -m everywhere`, which needs the system resolver to connect to the printer at creation, so it
  can't use the `.local`/`dnssd` name. Instead `systemd.services.nixsurfer-printer` resolves the IP via
  `avahi-resolve`, builds the IPP-Everywhere PPD over that IP, then pins the deviceUri to the `dnssd://`
  name — which CUPS's own dnssd backend re-resolves via avahi at each print. So the printer needs **no
  static IP / DHCP reservation**; the queue survives its address changing. (Fixing `nsncd`↔`nss-mdns`
  later would let this collapse back to a plain `ensurePrinters` + `dnssd://`.)

## Alternatives considered

- **Vendor drivers up front (hplip / gutenprint / etc.).** Deferred: the printer model isn't fixed yet
  and most modern network printers are driverless (IPP Everywhere). Add the specific driver when needed.
- **simple-scan (the estate / nixmain choice).** Proven and dead-simple, but it's a GTK app on a KDE
  tablet; skanpage is the native, touch-first fit. simple-scan stays a trivial swap if skanpage disappoints.
- **USB-only / no mDNS.** Rejected: the printer is on the network, and a non-technical user shouldn't
  hand-configure IPs; mDNS discovery is the whole point.
