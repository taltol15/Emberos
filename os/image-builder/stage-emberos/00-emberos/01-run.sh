#!/bin/bash -e
# Install EmberOS into the image with the same installer used on existing
# systems, so both installation paths stay identical.
rm -rf "${ROOTFS_DIR}/tmp/emberos-src"
cp -a files/emberos-src "${ROOTFS_DIR}/tmp/emberos-src"
on_chroot <<CHROOT
/tmp/emberos-src/scripts/install/install.sh --image-build --appliance-display
rm -rf /tmp/emberos-src
CHROOT
