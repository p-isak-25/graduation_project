-- Epoch Pulse. TimescaleDB schema
-- This file is mounted into /docker-entrypoint-initdb.d/ and runs on first startup.

CREATE EXTENSION IF NOT EXISTS timescaledb;

SET TIME ZONE 'UTC';

CREATE OR REPLACE FUNCTION public.touch_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

CREATE TABLE IF NOT EXISTS public.stock_prices (
    symbol TEXT NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    price DOUBLE PRECISION NOT NULL,
    open DOUBLE PRECISION,
    high DOUBLE PRECISION,
    low DOUBLE PRECISION,
    close DOUBLE PRECISION,
    volume BIGINT,
    change_percent DOUBLE PRECISION,
    source TEXT NOT NULL DEFAULT 'anomaly-sentinel',
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (symbol, timestamp)
);

SELECT create_hypertable('public.stock_prices', 'timestamp', if_not_exists => TRUE, migrate_data => TRUE);

CREATE TRIGGER stock_prices_touch_updated_at
BEFORE UPDATE ON public.stock_prices
FOR EACH ROW
EXECUTE FUNCTION public.touch_updated_at();

CREATE INDEX IF NOT EXISTS idx_stock_prices_symbol_timestamp_desc
    ON public.stock_prices (symbol, timestamp DESC);

CREATE TABLE IF NOT EXISTS public.anomalies (
    anomaly_id UUID PRIMARY KEY,
    symbol TEXT NOT NULL,
    event_time TIMESTAMPTZ NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL,
    price DOUBLE PRECISION NOT NULL,
    previous_price DOUBLE PRECISION,
    change_percent DOUBLE PRECISION,
    algorithm TEXT NOT NULL,
    score DOUBLE PRECISION NOT NULL,
    message TEXT NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    source TEXT NOT NULL DEFAULT 'anomaly-sentinel',
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TRIGGER anomalies_touch_updated_at
BEFORE UPDATE ON public.anomalies
FOR EACH ROW
EXECUTE FUNCTION public.touch_updated_at();

CREATE INDEX IF NOT EXISTS idx_anomalies_symbol_event_time_desc
    ON public.anomalies (symbol, event_time DESC);

CREATE INDEX IF NOT EXISTS idx_anomalies_detected_at_desc
    ON public.anomalies (detected_at DESC);

CREATE TABLE IF NOT EXISTS public.news_analysis (
    news_id UUID PRIMARY KEY,
    anomaly_id UUID NOT NULL REFERENCES public.anomalies (anomaly_id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('DONE', 'DROPPED')),
    published_at TIMESTAMPTZ NOT NULL,
    source TEXT NOT NULL,
    url TEXT NOT NULL,
    summary_model TEXT,
    nli_result JSONB,
    absa_result JSONB,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TRIGGER news_analysis_touch_updated_at
BEFORE UPDATE ON public.news_analysis
FOR EACH ROW
EXECUTE FUNCTION public.touch_updated_at();

CREATE INDEX IF NOT EXISTS idx_news_analysis_symbol_status_published_at_desc
    ON public.news_analysis (symbol, status, published_at DESC);

CREATE INDEX IF NOT EXISTS idx_news_analysis_anomaly_id
    ON public.news_analysis (anomaly_id);

CREATE INDEX IF NOT EXISTS idx_news_analysis_published_at_desc
    ON public.news_analysis (published_at DESC);

CREATE INDEX IF NOT EXISTS idx_news_analysis_metadata_gin
    ON public.news_analysis USING GIN (metadata);
