#!/bin/sh
set -eu

# Fail closed before the official envsubst step; do not accept Nginx syntax/CIDRs in input.
printf '%s\n' "${PUBLIC_HOSTNAME:-}" | awk '
  length($0) > 253 || $0 !~ /\./ { exit 1 }
  { n=split($0,a,"."); for(i=1;i<=n;i++)
      if(length(a[i])<1 || length(a[i])>63 || a[i] !~ /^[a-z0-9]([a-z0-9-]*[a-z0-9])?$/) exit 1 }
  END { if(NR != 1) exit 1 }
' || { echo 'A confirmed lowercase DNS hostname is required.' >&2; exit 1; }

printf '%s\n' "${CEPRJ3_EGRESS_IPV4:-}" | awk -F. '
  NF != 4 { exit 1 }
  { for(i=1;i<=4;i++) if($i !~ /^(0|[1-9][0-9]*)$/ || $i+0>255) exit 1 }
  END { if(NR != 1) exit 1 }
' || { echo 'One confirmed IPv4 is required; lists and CIDRs are forbidden.' >&2; exit 1; }

test -r "/etc/letsencrypt/live/${PUBLIC_HOSTNAME}/fullchain.pem" &&
test -r "/etc/letsencrypt/live/${PUBLIC_HOSTNAME}/privkey.pem" || {
  echo 'The configured hostname needs an existing readable certificate and private key.' >&2
  exit 1
}
