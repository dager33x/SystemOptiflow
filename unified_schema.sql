-- SystemOptiflow Unified Database Schema
-- Includes Users and Reports tables

-- Enable UUID extension
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. USERS TABLE
CREATE TABLE IF NOT EXISTS public.users (
    user_id UUID DEFAULT uuid_generate_v4() PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL UNIQUE,
    first_name TEXT,
    last_name TEXT,
    password_hash TEXT NOT NULL,
    role TEXT DEFAULT 'operator', -- 'admin' or 'operator'
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    approval_status TEXT NOT NULL DEFAULT 'pending'
        CONSTRAINT users_approval_status_check CHECK (approval_status IN ('pending', 'approved', 'rejected')),
    reviewed_by UUID,
    reviewed_at TIMESTAMPTZ,
    rejection_reason TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    last_login TIMESTAMPTZ
);

-- 2. VEHICLES TABLE (Traffic Flow)
CREATE TABLE IF NOT EXISTS public.vehicles (
    vehicle_id UUID DEFAULT uuid_generate_v4() PRIMARY KEY,
    vehicle_type TEXT, -- 'car', 'truck', 'bus', 'motorcycle'
    lane INTEGER,
    detected_at TIMESTAMPTZ DEFAULT NOW(),
    speed FLOAT -- Estimted speed (optional)
);

-- 3. VIOLATIONS TABLE (Red Light/Speeding)
CREATE TABLE IF NOT EXISTS public.violations (
    violation_id UUID DEFAULT uuid_generate_v4() PRIMARY KEY,
    vehicle_id UUID, -- Link to vehicle if possible (optional)
    violation_type TEXT NOT NULL, -- 'Red Light Violation', 'Speeding'
    lane INTEGER,
    source TEXT DEFAULT 'SYSTEM', -- 'SYSTEM' or 'MANUAL'
    timestamp TIMESTAMPTZ DEFAULT NOW(),
    image_url TEXT -- Path to snapshot (optional)
);

-- 4. ACCIDENTS TABLE (Incident Reporting)
CREATE TABLE IF NOT EXISTS public.accidents (
    accident_id UUID DEFAULT uuid_generate_v4() PRIMARY KEY,
    lane INTEGER,
    severity TEXT DEFAULT 'Moderate', -- 'Minor', 'Moderate', 'Severe'
    detection_type TEXT DEFAULT 'SYSTEM', -- 'SYSTEM' or 'MANUAL'
    description TEXT,
    reported_by TEXT, -- User ID or Name
    timestamp TIMESTAMPTZ DEFAULT NOW(),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    status TEXT DEFAULT 'pending', -- Legacy field; workflow uses response_status below
    image_url TEXT,
    resolved BOOLEAN DEFAULT FALSE,
    review_status TEXT NOT NULL DEFAULT 'unreviewed'
        CHECK (review_status IN ('unreviewed', 'confirmed', 'false_detection', 'needs_investigation')),
    response_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (response_status IN ('pending', 'acknowledged', 'responding', 'resolved')),
    reviewed_by UUID,
    reviewed_by_name TEXT,
    reviewed_at TIMESTAMPTZ,
    review_note TEXT,
    response_by UUID,
    response_by_name TEXT,
    response_at TIMESTAMPTZ,
    response_note TEXT,
    workflow_version INTEGER NOT NULL DEFAULT 0,
    workflow_history JSONB NOT NULL DEFAULT '[]'::jsonb
);

-- 5. EMERGENCY EVENTS TABLE (Ambulance/Fire)
CREATE TABLE IF NOT EXISTS public.emergency_events (
    event_id UUID DEFAULT uuid_generate_v4() PRIMARY KEY,
    vehicle_type TEXT, -- 'ambulance', 'fire_truck', 'police'
    lane INTEGER,
    action_taken TEXT, -- 'Green Light Forced', etc.
    timestamp TIMESTAMPTZ DEFAULT NOW()
);

-- 6. REPORTS TABLE (Issue Tracking)
CREATE TABLE IF NOT EXISTS public.reports (
    report_id UUID DEFAULT uuid_generate_v4() PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT,
    images JSONB NOT NULL DEFAULT '[]'::jsonb,
    priority TEXT CHECK (priority IN ('Low', 'Medium', 'High')) DEFAULT 'Medium',
    status TEXT CHECK (status IN ('Open', 'In Progress', 'Resolved', 'Closed')) DEFAULT 'Open',
    author_id UUID REFERENCES public.users(user_id) ON DELETE SET NULL,
    author_name TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 7. SYSTEM LOGS TABLE
CREATE TABLE IF NOT EXISTS public.system_logs (
    log_id UUID DEFAULT uuid_generate_v4() PRIMARY KEY,
    event_type TEXT, -- 'ACCIDENT_DETECTED', 'VIOLATION_DETECTED', etc.
    description TEXT,
    timestamp TIMESTAMPTZ DEFAULT NOW()
);

-- 8. ROW LEVEL SECURITY (RLS)
-- Enable RLS
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.reports ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.vehicles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.violations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.accidents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.emergency_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.system_logs ENABLE ROW LEVEL SECURITY;

-- Policies for USERS
-- Allow users to view their own data
CREATE POLICY "Users can view own data" ON public.users
    FOR SELECT USING (auth.uid() = user_id);

-- Global Read Access for Dashboard Data
-- Allow all authenticated users to view reports
CREATE POLICY "Enable read access for all users" ON public.reports
    FOR SELECT USING (true);
CREATE POLICY "Enable read access for vehicles" ON public.vehicles FOR SELECT USING (true);
CREATE POLICY "Enable read access for violations" ON public.violations FOR SELECT USING (true);
CREATE POLICY "Enable read access for accidents" ON public.accidents FOR SELECT USING (true);
CREATE POLICY "Enable read access for emergency" ON public.emergency_events FOR SELECT USING (true);
CREATE POLICY "Enable read access for logs" ON public.system_logs FOR SELECT USING (true);

-- Insert Access for System/Authenticated Users
-- Allow authenticated users to insert reports
CREATE POLICY "Enable insert for authenticated users" ON public.reports
    FOR INSERT WITH CHECK (true);
CREATE POLICY "Enable insert for vehicles" ON public.vehicles FOR INSERT WITH CHECK (true);
CREATE POLICY "Enable insert for violations" ON public.violations FOR INSERT WITH CHECK (true);
CREATE POLICY "Enable insert for accidents" ON public.accidents FOR INSERT WITH CHECK (true);
CREATE POLICY "Enable insert for emergency" ON public.emergency_events FOR INSERT WITH CHECK (true);
CREATE POLICY "Enable insert for logs" ON public.system_logs FOR INSERT WITH CHECK (true);

-- Allow admins/authors to update reports
CREATE POLICY "Enable update for users based on email" ON public.reports
    FOR UPDATE USING (true);

-- 9. INDEXES
CREATE INDEX IF NOT EXISTS idx_reports_status ON public.reports(status);
CREATE INDEX IF NOT EXISTS idx_reports_priority ON public.reports(priority);
CREATE INDEX IF NOT EXISTS idx_users_username ON public.users(username);
CREATE INDEX IF NOT EXISTS idx_accidents_time ON public.accidents(timestamp);
CREATE INDEX IF NOT EXISTS idx_violations_time ON public.violations(timestamp);
