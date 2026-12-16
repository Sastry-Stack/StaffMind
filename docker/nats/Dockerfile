# StaffMind — NATS image.
#
# Wraps nats:2.10-alpine to bake in JetStream + the monitoring listener.
# JetStream is required by the app for event durability — without -js,
# nats becomes ephemeral and the event bus drops messages on restart.

FROM nats:2.10-alpine

# 4222: client connections; 8222: monitoring + healthz.
EXPOSE 4222 8222

# -js enables JetStream (durable streams + consumer groups).
# -m 8222 turns on the HTTP monitoring endpoint that the healthcheck below
# probes. Without -m the /healthz endpoint doesn't exist.
CMD ["-js", "-m", "8222"]

HEALTHCHECK --interval=5s --timeout=3s --retries=10 \
  CMD wget --spider -q http://localhost:8222/healthz || exit 1
