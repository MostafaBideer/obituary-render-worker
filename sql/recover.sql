-- Obituary render watchdog (2026-12-13)
--
-- Why this exists: the render service marks a job whose 600 s lease ran out as needs_attention, and the
-- queue query only offers submissions that have no preview job row at all. So one failed claim takes a
-- case out of the queue for good; nothing in the server re-queues it. This function archives such a job
-- and removes the row, which puts the submission back in the normal /list queue where the worker claims
-- it again through the ordinary, gated path.
--
-- It never touches the gates: no field, date, Hijri or coverage rule is bypassed, and a case that stopped
-- at a gate keeps its failure. Only transient failures are retried, at most twice (three attempts total).

create table if not exists public.intake_preview_recoveries (
  id            bigserial primary key,
  preview_id    uuid        not null,
  submission_id text        not null,
  state         text        not null,
  lease_generation integer  not null,
  result        text,
  job           text,
  job_created   bigint,
  reason        text        not null,
  attempt       integer     not null,
  archived_at   timestamptz not null default now()
);
create index if not exists intake_preview_recoveries_submission
  on public.intake_preview_recoveries (submission_id);

-- transient failures the worker can simply retry
create or replace function public.render_retryable_code(p text) returns boolean
language sql immutable as $$
  select coalesce(p, '') in ('lease_expired', 'render_execution_failed', 'renderer_unavailable')
$$;

create or replace function public.render_recover(p_limit integer default 1, p_max_attempts integer default 3)
returns table (submission_id text, preview_id uuid, reason text, attempt integer)
language plpgsql
as $$
declare
  r record;
  n integer;
begin
  for r in
    select j.id, j.submission_id, j.state, j.lease_generation, j.result, j.job, j.created
      from public.intake_preview_jobs j
      join public.intake_submissions s on s.id = j.submission_id
     where j.state in ('needs_attention', 'render_failed')
       and s.state = 'validation_pending'
       and s.case_id is null
       and s.test_only = 0
       and j.lease_until <= (extract(epoch from now())::bigint - 60)          -- 60 s of grace, never a live run
       and public.render_retryable_code((j.result::jsonb) ->> 'errorCode')
       and j.lease_generation < p_max_attempts
       and not exists (select 1 from public.intake_preview_jobs p
                        where p.submission_id = j.submission_id
                          and (p.lease_generation > j.lease_generation
                               or (p.state = 'rendering'
                                   and p.lease_until > extract(epoch from now())::bigint)))
       and not exists (select 1 from public.case_registry cr
                         join public.owner_registry_deletions d on d.registry_id = cr.id
                        where cr.submission_id = j.submission_id and d.restored_at is null)
       and not exists (select 1 from public.case_registry cr
                        where cr.submission_id = j.submission_id and cr.is_test = 1)
       and exists (select 1 from public.intake_outbox o
                    where o.submission_id = j.submission_id and o.state = 'pending')
       and exists (select 1 from public.owner_settings os where os.id = 1 and os.render_paused = 0)
       and (select count(*) from public.intake_preview_recoveries rc
             where rc.submission_id = j.submission_id) < p_max_attempts - 1
     order by j.created
     limit p_limit
  loop
    n := 1 + (select count(*) from public.intake_preview_recoveries rc where rc.submission_id = r.submission_id);

    insert into public.intake_preview_recoveries
      (preview_id, submission_id, state, lease_generation, result, job, job_created, reason, attempt)
    values
      (r.id, r.submission_id, r.state, r.lease_generation, r.result, r.job, r.created,
       coalesce((r.result::jsonb) ->> 'errorCode', 'unknown'), n);

    delete from public.intake_preview_chunks      where preview_id = r.id;
    delete from public.intake_preview_outputs     where preview_id = r.id;
    delete from public.intake_preview_thumbnails  where preview_id = r.id;
    delete from public.intake_preview_jobs        where id = r.id and state in ('needs_attention', 'render_failed');

    submission_id := r.submission_id;
    preview_id    := r.id;
    reason        := coalesce((r.result::jsonb) ->> 'errorCode', 'unknown');
    attempt       := n;
    return next;
  end loop;
end;
$$;

-- A case that has used every attempt, or that stopped for a reason a machine must not decide,
-- gets one stall alert so the owner sees it in the app instead of it sitting silently.
create or replace function public.render_flag_exhausted() returns integer
language plpgsql
as $$
declare
  n integer := 0;
  r record;
begin
  for r in
    select j.submission_id
      from public.intake_preview_jobs j
      join public.intake_submissions s on s.id = j.submission_id
     where j.state in ('needs_attention', 'render_failed')
       and s.state = 'validation_pending'
       and s.case_id is null
       and s.test_only = 0
       and not exists (select 1 from public.intake_preview_jobs p
                        where p.submission_id = j.submission_id
                          and p.lease_generation > j.lease_generation)
       and (select count(*) from public.intake_preview_recoveries rc
             where rc.submission_id = j.submission_id) >= 2
       and not exists (select 1 from public.stall_alerts a
                        where a.submission_id = j.submission_id
                          and a.reason = 'render_retry_exhausted'
                          and not a.acked)
  loop
    insert into public.stall_alerts (submission_id, reason, waited_s)
    values (r.submission_id, 'render_retry_exhausted',
            (select coalesce(extract(epoch from now())::bigint - min(j2.created), 0)
               from public.intake_preview_jobs j2 where j2.submission_id = r.submission_id));
    n := n + 1;
  end loop;
  return n;
end;
$$;

-- One minute of the watchdog: retry what can be retried, flag what cannot.
create or replace function public.render_watchdog(p_limit integer default 1)
returns jsonb
language plpgsql
as $$
declare
  recovered jsonb;
  flagged integer;
begin
  select coalesce(jsonb_agg(to_jsonb(x)), '[]'::jsonb) into recovered from public.render_recover(p_limit) x;
  flagged := public.render_flag_exhausted();
  return jsonb_build_object('recovered', recovered, 'flagged', flagged, 'at', now());
end;
$$;
