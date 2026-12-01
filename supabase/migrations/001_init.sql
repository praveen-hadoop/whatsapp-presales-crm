-- WhatsApp pre-sales CRM: core tables.
-- Apply with: supabase db push   (or paste into the Supabase SQL editor)

create extension if not exists "pgcrypto";

-- One row per person who has messaged the business
create table if not exists public.leads (
    id               uuid primary key default gen_random_uuid(),
    wa_id            text not null unique,              -- WhatsApp number (E.164, no +)
    profile_name     text,
    name             text,
    business_name    text,
    service_interest text,
    budget           text,
    timeline         text,
    city             text,
    language         text default 'en',
    score            int  not null default 0 check (score between 0 and 100),
    stage            text not null default 'new'
                     check (stage in ('new','engaged','qualified','hot','handoff','closed_won','closed_lost')),
    needs_human      boolean not null default false,
    owner            text,                               -- assigned sales rep
    last_message_at  timestamptz,
    created_at       timestamptz not null default now(),
    updated_at       timestamptz not null default now()
);

-- Every inbound and outbound WhatsApp message, linked to its lead
create table if not exists public.messages (
    id            uuid primary key default gen_random_uuid(),
    lead_id       uuid not null references public.leads(id) on delete cascade,
    wa_message_id text unique,                           -- for idempotency (webhooks can repeat)
    direction     text not null check (direction in ('inbound','outbound')),
    body          text not null,
    msg_type      text not null default 'text',
    created_at    timestamptz not null default now()
);

-- Audit trail of what changed on a lead and why
create table if not exists public.lead_events (
    id         uuid primary key default gen_random_uuid(),
    lead_id    uuid not null references public.leads(id) on delete cascade,
    event      text not null,                            -- e.g. stage_changed, fields_extracted, handoff
    details    jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create index if not exists idx_messages_lead_time on public.messages (lead_id, created_at);
create index if not exists idx_leads_stage_score  on public.leads (stage, score desc);
create index if not exists idx_events_lead_time   on public.lead_events (lead_id, created_at);

-- Keep updated_at current
create or replace function public.touch_updated_at() returns trigger
language plpgsql as $$
begin
    new.updated_at = now();
    return new;
end $$;

drop trigger if exists trg_leads_updated on public.leads;
create trigger trg_leads_updated before update on public.leads
for each row execute function public.touch_updated_at();

-- Row Level Security: the webhook uses the service-role key (bypasses RLS).
-- Signed-in staff can read and update leads from a dashboard; anonymous users get nothing.
alter table public.leads       enable row level security;
alter table public.messages    enable row level security;
alter table public.lead_events enable row level security;

create policy "staff read leads"     on public.leads       for select to authenticated using (true);
create policy "staff update leads"   on public.leads       for update to authenticated using (true);
create policy "staff read messages"  on public.messages    for select to authenticated using (true);
create policy "staff read events"    on public.lead_events for select to authenticated using (true);

-- Handy view for a sales dashboard: hottest leads first
create or replace view public.lead_pipeline as
select l.id, l.name, l.profile_name, l.wa_id, l.business_name, l.service_interest,
       l.budget, l.timeline, l.score, l.stage, l.needs_human, l.owner, l.last_message_at,
       (select count(*) from public.messages m where m.lead_id = l.id) as message_count
from public.leads l
order by l.needs_human desc, l.score desc, l.last_message_at desc nulls last;
