# Media manifests

`media-licenses.json` is the authoritative license and attribution inventory
for media distributed with EmberOS. Every scene shipped in an image or release
asset must have an entry here **and** a matching `license` block in its
`scene.json`. CI will enforce this from Phase 4.
