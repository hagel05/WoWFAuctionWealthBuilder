# Scanner + API for a server such as TrueNAS. Mount a volume at /data.
# Published as ghcr.io/hagel05/wowfauctionwealthbuilder:latest (see compose.yaml).
FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/hagel05/WoWFAuctionWealthBuilder" \
      org.opencontainers.image.description="WoW Forever Auction House flip scanner and API"
WORKDIR /app
COPY pyproject.toml README.md ./
COPY wowflip ./wowflip
RUN pip install --no-cache-dir .
ENV WOWFLIP_DATA_DIR=/data \
    WOWFLIP_REPORT_DIR=/data/reports \
    WOWFLIP_ITEM_OVERRIDE_CSV=/data/items_override.csv \
    WOWFLIP_CONFIG=/data/config.toml \
    PYTHONUNBUFFERED=1
VOLUME /data
# API for the sync helpers on your PCs (see README, "In-game addon").
EXPOSE 8787
HEALTHCHECK --interval=5m --timeout=10s --start-period=2m \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=5)"
# Scans right away when the container starts, then at :20 every hour.
CMD ["wowflip", "serve", "--with-scanner"]
