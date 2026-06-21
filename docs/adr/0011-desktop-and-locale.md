# 11. Desktop & locale: GNOME/Wayland, German, zram

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

nixsurfer is a 2-in-1 tablet used primarily by touch, and is the template for mum's
machine. The desktop must be touch-first and discoverable, not a power-user rice.

## Decision

- **GNOME on Wayland** (`gdm`): best touch / gestures / on-screen keyboard / auto-rotation
  for a Surface, and the closest match to what mum will want — so a truer proof-of-concept.
- **Locale:** German keyboard (`console.keyMap = "de"`, `xkb.layout = "de"`),
  `time.timeZone = "Europe/Berlin"`, `i18n.defaultLocale = "en_US.UTF-8"`.
- **Swap:** **zram** (`zstd`), no disk swap — matches the prior setup and the 8 GB / small
  NVMe (ADR-0010).

## Consequences

- Touch UX works without configuration; mum's machine inherits the same DE.
- Daniel's NixMain Hyprland rice is intentionally **not** carried over to the tablet.

## Alternatives considered

- **Hyprland (NixMain rice).** Rejected: a tiling WM is awkward by touch on a tablet.
- **KDE Plasma.** Viable and also Windows-like; GNOME chosen for touch/gesture polish.
- **GNOME now + an optional Hyprland session later.** Possible if Daniel wants tiling when
  docked with a keyboard; not in scope for the first install.
