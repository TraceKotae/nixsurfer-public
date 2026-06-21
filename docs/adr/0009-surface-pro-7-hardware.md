# 9. Surface Pro 7+ hardware enablement

- Status: Proposed
- Date: 2026-06-21
- Deciders: Daniel

## Context

nixsurfer is a Microsoft Surface Pro 7+ (Intel). Surfaces need the linux-surface kernel
patches and firmware for touch, sensors, cameras, and power.

## Findings (authoritative)

From the repo's hand-authored `hardware-configuration.nix` + `README.md`, **confirmed by a
live SSH probe on 2026-06-21** (running Arch `6.19.8-arch1-3-surface`):

- **Model:** Surface Pro 7+ · Intel **Core i5-1135G7** (Tiger Lake) · **8 GB** RAM.
- **Disk:** single **128 GB** NVMe (SK hynix HFM128GDGTNG-87A0A, ≈119 GiB usable), stable
  id `/dev/disk/by-id/nvme-eui.ace42e00054fd726` (present & confirmed live).
- **Network:** Intel **AX201** Wi-Fi — **the only NIC; no Ethernet port** (drives the
  install transport, ADR-0010, and the Wi-Fi `--extra-files`, ADR-0006).
- **GPU:** Intel **Iris Xe** (`i915`).
- **Firmware/boot:** UEFI + systemd-boot · **Secure Boot in setup-mode** · **TPM2 present**
  · **unencrypted** — kept so by decision (no at-rest encryption — ADR-0010; Secure Boot — ADR-0012).

## Decision

- `nixos-hardware.nixosModules.microsoft-surface-pro-intel` (linux-surface kernel,
  firmware, touch/sensor/camera quirks).
- `hardware.enableRedistributableFirmware = true` (iwlwifi AX201 — **required**, Wi-Fi is
  the only link).
- `hardware.graphics.enable` (Iris Xe); early-KMS `i915` in initrd.
- `hardware.sensor.iio.enable` (accelerometer → screen auto-rotation, tablet use).
- initrd `availableKernelModules`: `nvme thunderbolt xhci_pci usb_storage sd_mod`;
  runtime `kvm-intel`; Intel microcode tied to redistributable firmware.

## Consequences

- Touch, rotation, Wi-Fi, and the iGPU work out of the box from `nixos-hardware`.
- The kernel is the linux-surface kernel (pinned, ADR-0005); kernel bumps are rare and
  deliberate.

## Alternatives considered

- **Stock NixOS kernel (no nixos-hardware).** Rejected: broken/partial touch, sensors,
  and Surface-specific power/firmware.
