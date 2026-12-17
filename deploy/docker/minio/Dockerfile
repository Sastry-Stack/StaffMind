# StaffMind — MinIO image.
#
# Wraps minio/minio:RELEASE.2024-02-09T21-25-16Z to bake in the server
# command + console port. Credentials must come from env vars at runtime.
#
# In Azure, replace this with Azure Blob Storage (which has an S3-compatible
# API). Keep this image only for local dev + single-VPS validation.

FROM minio/minio:RELEASE.2024-02-09T21-25-16Z

# 9000: S3-compatible API. 9001: web console.
EXPOSE 9000 9001

# Persistent data lives on /data. Mount a volume here in docker-compose so
# uploaded objects survive container restarts.
VOLUME ["/data"]

# Credentials come from MINIO_ROOT_USER and MINIO_ROOT_PASSWORD at runtime
# (set in docker-compose env). Never bake them in.

# Healthcheck: the minio/minio scratch image has neither curl nor wget,
# but `mc` is bundled and `mc ready local` is the officially recommended
# probe. The "local" alias is auto-configured on startup.
HEALTHCHECK --interval=5s --timeout=3s --retries=20 --start-period=15s \
  CMD mc ready local || exit 1

ENTRYPOINT ["minio"]
CMD ["server", "/data", "--console-address", ":9001"]
