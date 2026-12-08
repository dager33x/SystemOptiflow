-- Store report attachments with the report so they can be viewed on any computer.
ALTER TABLE public.reports
    ADD COLUMN IF NOT EXISTS images JSONB NOT NULL DEFAULT '[]'::jsonb;

NOTIFY pgrst, 'reload schema';
