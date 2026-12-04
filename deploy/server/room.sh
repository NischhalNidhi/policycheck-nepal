#!/bin/sh
# Run on the Hostinger server (as root) to create the PolicyCheck room. Safe to run again.
# The room is small and walled off: half a CPU core, 1 GiB memory, 8 GiB disk, and it can reach only the public
# internet (never the other rooms, the server itself apart from DNS/DHCP, IPv6, or the private WireGuard link).
set -eu
ROOM=policycheck
if ! incus info "$ROOM" >/dev/null 2>&1; then
  incus init images:debian/13 "$ROOM" -c boot.autostart=true -c boot.autostart.priority=10 -d root,size=8GiB
fi
incus config set "$ROOM" limits.cpu=1 limits.cpu.allowance=50% limits.cpu.priority=1 \
  limits.memory=1GiB limits.memory.enforce=hard limits.memory.swap=false limits.processes=600 \
  security.nesting=false security.privileged=false
# Egress wall. Reject rules are applied before allow rules in Incus ACLs.
if ! incus network acl show pc-wall >/dev/null 2>&1; then incus network acl create pc-wall; fi
HOST_IPS="${HOST_IPS:-189.72.191.38}"
incus network acl edit pc-wall <<ACL
description: PolicyCheck room - public internet only (no IPv6, no private ranges, not this server)
egress:
- action: reject
  protocol: tcp
  destination: 10.90.0.1
  destination_port: 1-52,54-65535
  state: enabled
- action: reject
  protocol: udp
  destination: 10.90.0.1
  destination_port: 1-52,54-66,68-65535
  state: enabled
- action: reject
  destination: 10.0.0.0-10.90.0.0,10.90.0.2-10.255.255.255,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,169.254.0.0/16,127.0.0.0/8,0.0.0.0/8,224.0.0.0/4,240.0.0.0-255.255.255.254,$HOST_IPS
  state: enabled
- action: reject
  destination: ::/0
  state: enabled
- action: allow
  state: enabled
ingress:
- action: reject
  source: 10.90.0.2-10.90.0.255,::/0
  state: enabled
- action: allow
  state: enabled
ACL
incus config device override "$ROOM" eth0 security.acls=pc-wall \
  security.acls.default.egress.action=allow security.acls.default.ingress.action=allow 2>/dev/null || \
incus config device set "$ROOM" eth0 security.acls=pc-wall \
  security.acls.default.egress.action=allow security.acls.default.ingress.action=allow
incus list "^$ROOM\$" -f csv -c s | grep -q RUNNING || incus start "$ROOM"
for i in $(seq 1 30); do incus exec "$ROOM" -- getent hosts deb.debian.org >/dev/null 2>&1 && break; sleep 2; done
echo "room ready"
