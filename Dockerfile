# Bookworm, not Alpine: the scored binary is also rebuilt with ASan and UBSan,
# which need glibc. python3 runs the oracle and the multi-case harness.
FROM gcc:13-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /work
ENV PYTHONDONTWRITEBYTECODE=1
