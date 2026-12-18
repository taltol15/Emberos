# Flash the EmberOS image (experimental)

> The image build is defined (`os/image-builder/`) but **has not been built or
> booted yet**. Use [install-on-raspberry-pi-os.md](install-on-raspberry-pi-os.md)
> for the Phase 1 checkpoint.

1. Download `emberos-rpi4-arm64-vX.Y.Z.img.xz` and `.sha256` from the release page.
2. Verify: `sha256sum -c emberos-rpi4-arm64-vX.Y.Z.img.xz.sha256`.
3. Flash with Raspberry Pi Imager (*Use custom*) or balenaEtcher. Imager's OS
   customisation may not be offered for custom images.
4. Optional, before first boot: edit `user-data` / `network-config` on the boot
   partition (FAT, readable on any computer) to add Wi-Fi or an SSH key - see
   `os/provisioning/cloud-init/`.
5. Insert, connect HDMI0, power on. The scene starts automatically.
6. No network after about 90 seconds (no cable, no Wi-Fi configured)? The device opens a
   setup Wi-Fi network and shows its name, password and address on the TV. Join it with a
   phone, open the address, set the page password with the code on the TV, then choose your
   home Wi-Fi on the System page (see web-management.md, "First start without a network").

Security defaults: SSH disabled, administrator account `emberadmin` locked
(no password), SSH host keys and machine-id generated on first boot.
