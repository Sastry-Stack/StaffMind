# StaffMind — Redis image.
#
# Wraps redis:7-alpine to bake in the dev-mode CMD (AOF persistence on).
# Production should use Azure Cache for Redis instead of this image —
# managed Redis comes with HA, automated backups, and TLS termination
# that this single-container setup does not provide.

FROM redis:7-alpine

EXPOSE 6379

# AOF persistence — appends every write to a log so a container restart
# doesn't lose data. Trade-off: a tiny bit more disk I/O. Production
# managed Redis uses RDB+AOF by default.
CMD ["redis-server", "--appendonly", "yes"]

HEALTHCHECK --interval=5s --timeout=3s --retries=10 \
  CMD redis-cli ping | grep -q PONG || exit 1
