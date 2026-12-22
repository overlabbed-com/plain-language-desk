# syntax=docker/dockerfile:1

# Builder: the full toolchain installs the package and its pure-python
# dependencies into a target directory. Nothing from this stage survives.
# The builder's python version must match the runtime image's — compiled
# wheels are ABI-bound (a cp312 wheel will not load on a 3.15 runtime).
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS builder
WORKDIR /build
COPY requirements.lock requirements-build.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements-build.lock \
    && pip install --no-cache-dir --no-deps --require-hashes --target=/app/site-packages -r requirements.lock
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps --no-build-isolation --target=/app/site-packages .

# Runtime: distroless python3-debian13:nonroot — non-root (uid 65532) by
# default, no shell, no package manager, pinned python minor (3.13).
# The digest pins the build this repo was verified against (2026-12-11);
# refresh it deliberately — rebuild, scan, re-pin — never by pulling a
# moving tag.
FROM gcr.io/distroless/python3-debian13@sha256:ea9e345788506e3b546f48ac256f461ab4c98bd08360878ae27fb1ec500304f0
ENV PYTHONUNBUFFERED=1 \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONPATH=/app/site-packages \
  PROFILES_DIR=/app/profiles
WORKDIR /app
COPY --from=builder /app/site-packages /app/site-packages
COPY profiles /app/profiles
EXPOSE 8080
ENTRYPOINT ["/usr/bin/python3", "-m", "plain_language_desk"]
