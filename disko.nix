# Disko layout for nixsurfer (Microsoft Surface Pro 7+).
# Single 128 GB NVMe -> GPT, 1 GiB FAT32 ESP + btrfs root with subvolumes.
# Mirrors the previous Arch layout (@ / @home / @log) with @nix added for NixOS
# (replaces Arch's @pkg). No swap partition: this machine uses zram (set in
# configuration.nix), matching the current setup.
#
# NO at-rest encryption (ADR-0010) — deliberate. These are service-consumer laptops for
# unexperienced users holding no persistent data; a boot passphrase is a usability/lockout
# burden (especially for meglaptop) with little to protect. Plain btrfs root, no LUKS.
#
# WARNING: applying this ERASES the entire disk. nixsurfer holds no persistent data (ADR-0010).
#
# Apply standalone:
#   sudo nix run github:nix-community/disko -- --mode destroy,format,mount ./disko.nix
# Or let nixos-anywhere consume it (import disko's nixosModule + this file in the flake).

let
  # btrfs mount options shared by every subvolume.
  btrfsOpts = [ "compress=zstd" "noatime" "discard=async" ];
in
{
  disko.devices.disk.main = {
    type = "disk";
    # Stable identifier for THIS SSD (SK hynix HFM128GDGTNG-87A0A, 128 GB; ~119 GiB usable).
    # Verify with `ls -l /dev/disk/by-id` before running.
    device = "/dev/disk/by-id/nvme-eui.ace42e00054fd726";
    content = {
      type = "gpt";
      partitions = {
        ESP = {
          priority = 1;
          name = "ESP";
          size = "1G";
          type = "EF00";
          content = {
            type = "filesystem";
            format = "vfat";
            mountpoint = "/boot";
            mountOptions = [ "umask=0077" ];
          };
        };
        root = {
          size = "100%";
          content = {
            type = "btrfs";
            extraArgs = [ "-f" ]; # force mkfs over any existing signature
            subvolumes = {
              "@"     = { mountpoint = "/";        mountOptions = btrfsOpts; };
              "@home" = { mountpoint = "/home";    mountOptions = btrfsOpts; };
              "@nix"  = { mountpoint = "/nix";     mountOptions = btrfsOpts; };
              "@log"  = { mountpoint = "/var/log"; mountOptions = btrfsOpts; };
            };
          };
        };
      };
    };
  };
}
