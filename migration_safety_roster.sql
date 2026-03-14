-- Run this in your Postgres database
-- Safety & Workforce Management Tables

-- Agent shift tracking (clock in/out)
CREATE TABLE IF NOT EXISTS agent_shifts (
    id SERIAL PRIMARY KEY,
    agent_id VARCHAR(50) NOT NULL,
    division VARCHAR(10) NOT NULL,
    specialty VARCHAR(100),
    clock_in TIMESTAMP NOT NULL DEFAULT NOW(),
    clock_out TIMESTAMP,
    tasks_count INTEGER DEFAULT 0,
    conversions INTEGER DEFAULT 0,
    performance_score FLOAT DEFAULT 0,
    status VARCHAR(20) DEFAULT 'active'
);

-- Index for fast roster queries
CREATE INDEX IF NOT EXISTS idx_agent_shifts_active ON agent_shifts(status, clock_in) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS idx_agent_shifts_division ON agent_shifts(division, status);

-- Table for success pattern recognition
CREATE TABLE IF NOT EXISTS success_patterns (
    id SERIAL PRIMARY KEY,
    timestamp TIMESTAMP DEFAULT NOW(),
    segment VARCHAR(100),
    winning_method VARCHAR(100),
    winning_page VARCHAR(100),
    conversion_rate FLOAT,
    agent_id VARCHAR(50),
    analysis JSONB
);

-- Customer profiles
CREATE TABLE IF NOT EXISTS customer_profiles (
    email VARCHAR(255) PRIMARY KEY,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW(),
    segment VARCHAR(100),
    discovery_source VARCHAR(100),
    discovery_context JSONB,
    interactions JSONB DEFAULT '[]',
    status VARCHAR(50) DEFAULT 'prospect',
    converted_at TIMESTAMP,
    revenue_total DECIMAL(10,2) DEFAULT 0,
    age_estimate INTEGER,
    interest_signals TEXT[]
);

-- Compliance log
CREATE TABLE IF NOT EXISTS compliance_log (
    id SERIAL PRIMARY KEY,
    timestamp TIMESTAMP DEFAULT NOW(),
    agent_id VARCHAR(50),
    url TEXT,
    action VARCHAR(50),
    allowed BOOLEAN,
    reason TEXT
);

-- Insert default safety state into settings (if present)
INSERT INTO settings (key, value) VALUES ('master_kill', 'false') ON CONFLICT (key) DO NOTHING;
INSERT INTO settings (key, value) VALUES ('div6_active', 'true') ON CONFLICT (key) DO NOTHING;
INSERT INTO settings (key, value) VALUES ('div2_active', 'true') ON CONFLICT (key) DO NOTHING;
