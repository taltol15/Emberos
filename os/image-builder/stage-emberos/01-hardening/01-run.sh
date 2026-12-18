#!/bin/bash -e
# No shared secrets or identities may ship in the image.
rm -f "${ROOTFS_DIR}/etc/ssh/"ssh_host_*_key*
on_chroot <<CHROOT
systemctl disable ssh.service >/dev/null 2>&1 || true
CHROOT
# The image must not contain any build-host or developer artefacts.
rm -rf "${ROOTFS_DIR}/root/.cache" "${ROOTFS_DIR}/root/.bash_history"
test ! -e "${ROOTFS_DIR}/var/lib/emberos/state.json"
# Keys and certificates are created on each device at first start (ADR-0011), and the
# setup Wi-Fi network only exists while a device is offline (provisioning.py).
test ! -e "${ROOTFS_DIR}/var/lib/emberos-web/tls"
test ! -e "${ROOTFS_DIR}/var/lib/emberos-web/web.db"
test ! -e "${ROOTFS_DIR}/etc/NetworkManager/system-connections/emberos-setup.nmconnection"
