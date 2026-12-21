# Workload image for OpenClaw-on-OpenShell.
# OpenShell needs: the user named in the policy's process.run_as_user (here `sandbox`).
# OpenClaw's remote filesystem bridge needs: /bin/sh, sleep, python3, GNU stat/readlink/find, mkdir/mv/rm/rmdir.
# The probes need curl. Nothing else is installed.
FROM ubuntu:24.04
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl python3 \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system sandbox \
 && useradd --system --gid sandbox --home-dir /sandbox --shell /bin/bash sandbox
