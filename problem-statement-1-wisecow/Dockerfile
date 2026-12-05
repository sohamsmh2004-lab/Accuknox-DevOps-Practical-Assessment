# Wisecow: Bash + netcat + fortune + cowsay, packaged as a small non-root image.
# debian:bookworm-slim = small, maintained, has all needed packages.
# (No "# syntax=" line on purpose: it makes Docker download an extra frontend
# image before building, which fails behind restrictive networks, and we use
# no feature that needs it.)
FROM debian:bookworm-slim

LABEL org.opencontainers.image.title="wisecow" \
      org.opencontainers.image.description="Wisecow (bash + netcat + fortune + cowsay) served on port 4499" \
      org.opencontainers.image.licenses="Apache-2.0"

# --no-install-recommends keeps the image small; fortunes-min provides the
# actual quote database (fortune-mod alone has none).
# Versions are unpinned on purpose: pinned Debian versions vanish from mirrors.
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      cowsay fortune-mod fortunes-min netcat-openbsd \
 && rm -rf /var/lib/apt/lists/*

# cowsay and fortune install to /usr/games, which is not on PATH by default.
ENV PATH="/usr/games:${PATH}"

# Run as an unprivileged user (never root).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin wisecow \
 && mkdir -p /app && chown wisecow:wisecow /app

WORKDIR /app
COPY --chown=wisecow:wisecow application-source/wisecow.sh /app/wisecow.sh

# Windows safety: strip CRLF line endings if the file was checked out on
# Windows (a CRLF script fails with "bad interpreter"), then make executable.
RUN sed -i 's/\r$//' /app/wisecow.sh && chmod 0755 /app/wisecow.sh

USER 10001:10001
EXPOSE 4499

# The script creates a named pipe ("response") in its working directory.
# /app is writable by the wisecow user, so a plain `docker run` works; on
# Kubernetes the root filesystem is read-only, so the Deployment runs the
# script from a writable /tmp volume instead (see k8s/deployment.yaml).
CMD ["/app/wisecow.sh"]
