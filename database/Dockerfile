FROM timescale/timescaledb:latest-pg17

# Copy the initialization script directly into the entrypoint directory
# This eliminates the need for volume mounting during deployment
COPY init.sql /docker-entrypoint-initdb.d/001-init.sql

# Environment variables are expected to be provided via docker-compose
