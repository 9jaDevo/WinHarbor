#!/bin/bash
# Used only on the ephemeral Ubuntu CI images.
set -eu
test "$GITHUB_ACTIONS" = true
probe() { /usr/bin/bwrap --new-session --unshare-pid --unshare-net --ro-bind / / --proc /proc -- /usr/bin/true; }
if ! probe; then
  # Grant only the packaged bwrap executable permission to create a
  # user namespace in this job. Keep the host-wide restriction on.
  sudo /usr/sbin/apparmor_parser -a <<'EOF'
abi <abi/4.0>,
profile winharbor-ci-bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
}
EOF
  probe
fi
